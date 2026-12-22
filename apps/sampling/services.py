"""خدمات أداة العينات (M8-03) — D-15: بلا افتراضيات إحصائية مثبتة."""

import csv
import hashlib
import math
import secrets
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO
from statistics import NormalDist

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.utils.translation import gettext as _

from apps.auditlog.service import record
from apps.workpapers.evidence import (
    OoxmlScanFailed,
    compute_sha256,
    contains_pan,
    decode_text_bytes,
    extract_ooxml_text,
)

MAX_COMMUNITY_FILE_BYTES = 10 * 1024 * 1024
MAX_POPULATION_ROWS = 100_000
ALLOWED_COMMUNITY_EXTENSIONS = {".csv", ".xlsx"}
COMMUNITY_MAGIC = {".csv": None, ".xlsx": b"PK\x03\x04"}
ITEM_REF_COLUMN_LABELS = ("item_ref", "معرف العنصر", "معرّف العنصر")


def _validate_community_file(uploaded_file):
    name = (uploaded_file.name or "").lower()
    extension = name[name.rfind("."):] if "." in name else ""
    if extension not in ALLOWED_COMMUNITY_EXTENSIONS:
        raise ValidationError(_("ملف المجتمع يجب أن يكون csv أو xlsx."))
    if uploaded_file.size > MAX_COMMUNITY_FILE_BYTES:
        raise ValidationError(_("حجم ملف المجتمع يتجاوز الحد المسموح (10 ميغابايت)."))
    magic = COMMUNITY_MAGIC[extension]
    if magic is not None:
        head = uploaded_file.read(8)
        uploaded_file.seek(0)
        if not head.startswith(magic):
            raise ValidationError(_("محتوى الملف لا يطابق امتداده."))
    return extension


def parse_population(uploaded_file):
    """يقرأ معرّفات العناصر من ملف المجتمع بعد الحدود ومسح PAN — بلا أي حفظ."""
    if not isinstance(uploaded_file, UploadedFile) or not hasattr(uploaded_file, "read"):
        raise ValidationError(_("يجب تمرير ملف مجتمع مرفوع."))
    extension = _validate_community_file(uploaded_file)
    content = uploaded_file.read()
    uploaded_file.seek(0)
    if extension == ".csv":
        text = decode_text_bytes(content)
        if contains_pan(text):
            raise ValidationError(_("ملف المجتمع يحوي رقم بطاقة كاملاً (PAN) — مرفوض قبل أي حفظ."))
        # النص المفكوك نفسه الذي فُحص (utf-8-sig ثم cp1256 الافتراضي في Excel العربي)، كما في استيراد المعاملات (م-49)
        try:
            rows = [row for row in csv.reader(StringIO(text, newline=None)) if row]
        except csv.Error as error:
            raise ValidationError(_("تعذّرت قراءة ملف csv — قد يكون تالفاً أو بصيغة غير مدعومة.")) from error
    else:
        try:
            sheet_text = extract_ooxml_text(uploaded_file)
        except OoxmlScanFailed as error:
            raise ValidationError(_("تعذّرت قراءة ملف xlsx — قد يكون تالفاً أو مضغوطاً بشكل زائد.")) from error
        if contains_pan(sheet_text):
            raise ValidationError(_("ملف المجتمع يحوي رقم بطاقة كاملاً (PAN) — مرفوض قبل أي حفظ."))
        import openpyxl

        try:
            workbook = openpyxl.load_workbook(BytesIO(content), data_only=True, read_only=True)
        except Exception as error:
            raise ValidationError(_("تعذّرت قراءة ملف xlsx — قد يكون تالفاً أو بصيغة غير مدعومة.")) from error
        cells = []
        for row in workbook.active.iter_rows(values_only=True):
            cells.append([value for value in row if value not in (None, "")])
            if len(cells) > MAX_POPULATION_ROWS + 1:
                raise ValidationError(_("عدد صفوف المجتمع يتجاوز الحد المسموح."))
        rows = [row for row in cells if row]
    if not rows:
        raise ValidationError(_("ملف المجتمع فارغ."))
    header = [str(value).strip() for value in rows[0]]
    ref_index = None
    for label in ITEM_REF_COLUMN_LABELS:
        if label in header:
            ref_index = header.index(label)
            break
    if ref_index is None:
        ref_index = 0
    refs = []
    seen = set()
    for row in rows[1:]:
        value = row[ref_index] if ref_index < len(row) else None
        ref = str(value).strip() if value not in (None, "") else ""
        if not ref:
            raise ValidationError(_("يوجد صف بلا معرّف عنصر — مطلوب في كل الصفوف."))
        if ref in seen:
            raise ValidationError(_("معرّف العنصر مكرر في ملف المجتمع: %s.") % ref)
        seen.add(ref)
        refs.append(ref)
        if len(refs) > MAX_POPULATION_ROWS:
            raise ValidationError(_("عدد صفوف المجتمع يتجاوز الحد المسموح."))
    if not refs:
        raise ValidationError(_("لا توجد عناصر في ملف المجتمع بعد صف العناوين."))
    return refs


def selection_hash(seed, item_ref):
    """بصمة الاختيار SHA-256(seed ‖ معرّف العنصر) — مستقلة عن إصدار Python."""
    return hashlib.sha256(seed.encode("utf-8") + item_ref.encode("utf-8")).hexdigest()


def select_sample(seed, item_refs, sample_size):
    """ترتيب العناصر بمقدار البصمة ثم أول n — نفس البذرة والمجتمع = نفس العينة."""
    if not seed:
        raise ValidationError(_("البذرة مطلوبة للاختيار القابل لإعادة الإنتاج."))
    if sample_size < 1:
        raise ValidationError(_("حجم العينة يجب أن يكون 1 على الأقل."))
    if sample_size > len(item_refs):
        raise ValidationError(_("حجم العينة أكبر من عدد عناصر المجتمع."))
    ordered = sorted(item_refs, key=lambda ref: (selection_hash(seed, ref), ref))
    return [
        (ref, selection_hash(seed, ref))
        for ref in ordered[:sample_size]
    ]


CONFIDENCE_LEVEL_MIN = Decimal("50")
CONFIDENCE_LEVEL_MAX = Decimal("99.99")
MARGIN_OF_ERROR_MIN = Decimal("0.01")
MARGIN_OF_ERROR_MAX = Decimal("50")
_PERCENT_QUANTUM = Decimal("0.01")


def _parse_percent(value, minimum, maximum, message):
    """نسبة مئوية بمنزلتين عشريتين كحد أقصى داخل المدى المسموح؛ غير ذلك (nan/inf/نص) مرفوض (م-47)."""
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValidationError(message) from error
    if not parsed.is_finite() or parsed != parsed.quantize(_PERCENT_QUANTUM) or not minimum <= parsed <= maximum:
        raise ValidationError(message)
    return parsed


def _ceil(value):
    # هامش صغير يمنع خطأ الفاصلة العائمة من رفع عدد صحيح تام (59.0000001 ← 59)
    return math.ceil(value - 1e-9)


def minimum_sample_size(size_method, confidence_level, margin_of_error, population_count):
    """الحجم الأدنى الذي تتطلبه المعاملات المُدخلة (م-47).

    - جداول العينات الخصائص (attribute): انحراف متوقع صفر، n = ln(1 − الثقة) ÷ ln(1 − معدل الانحراف المقبول).
    - كوكران (cochran): n0 = z² × p(1 − p) ÷ e² بأسوأ تباين p = 0.5، ثم تصحيح المجتمع المحدود.
    - الحجم الثابت (fixed): يختار المدقق الحجم، لكنه لا يقل عن حجم كوكران، وإلا كانت الثقة والهامش
      المسجّلان ادعاءً لا يسنده الحجم.
    لا يتجاوز الناتج حجم المجتمع.
    """
    from .models import SamplingSizeMethod

    confidence = float(confidence_level) / 100
    margin = float(margin_of_error) / 100
    population_count = int(population_count)
    if size_method == SamplingSizeMethod.ATTRIBUTE:
        size = _ceil(math.log(1 - confidence) / math.log(1 - margin))
    else:
        z = NormalDist().inv_cdf(1 - (1 - confidence) / 2)
        n0 = z * z * 0.25 / (margin * margin)
        size = _ceil(n0 / (1 + (n0 - 1) / population_count))
    return max(1, min(size, population_count))


def _validated_statistics(confidence_level, margin_of_error, size_method):
    from .models import SamplingSizeMethod

    if confidence_level in (None, "") or margin_of_error in (None, "") or not size_method:
        raise ValidationError(_("قيم مستوى الثقة وهامش الخطأ وطريقة الحجم إدخال صريح إلزامي."))
    if size_method not in SamplingSizeMethod.values:
        raise ValidationError(_("طريقة تحديد حجم العينة غير معروفة."))
    confidence = _parse_percent(
        confidence_level,
        CONFIDENCE_LEVEL_MIN,
        CONFIDENCE_LEVEL_MAX,
        _("مستوى الثقة يجب أن يكون نسبة بين 50 و99.99 بمنزلتين عشريتين على الأكثر."),
    )
    margin = _parse_percent(
        margin_of_error,
        MARGIN_OF_ERROR_MIN,
        MARGIN_OF_ERROR_MAX,
        _("هامش الخطأ يجب أن يكون نسبة أكبر من صفر حتى 50 بمنزلتين عشريتين على الأكثر."),
    )
    return confidence, margin


@transaction.atomic
def execute_run(
    user,
    engagement,
    *,
    method,
    population_file,
    sample_size,
    population_source,
    confidence_level=None,
    margin_of_error=None,
    size_method="",
):
    from .models import (
        ALGORITHM_VERSION,
        SamplingItem,
        SamplingMethod,
        SamplingRun,
    )

    if method not in SamplingMethod.values:
        raise ValidationError(_("أسلوب العينة غير معروف."))
    refs = parse_population(population_file)
    digest = compute_sha256(population_file)
    if SamplingRun.objects.filter(engagement=engagement, community_sha256=digest).exists():
        raise ValidationError(_("نُفِّذت عينة سابقة من نفس ملف المجتمع لهذه المهمة."))
    seed = ""
    minimum = None
    if method == SamplingMethod.STATISTICAL:
        confidence_level, margin_of_error = _validated_statistics(confidence_level, margin_of_error, size_method)
        try:
            sample_size = int(sample_size)
        except (TypeError, ValueError) as error:
            raise ValidationError(_("حجم العينة يجب أن يكون رقماً.")) from error
        minimum = minimum_sample_size(size_method, confidence_level, margin_of_error, len(refs))
        if sample_size < minimum:
            raise ValidationError(
                _("حجم العينة أقل من الحد الأدنى (%(minimum)s) الذي تتطلبه قيم الثقة والهامش وطريقة الحجم المُدخلة.")
                % {"minimum": minimum}
            )
        seed = secrets.token_hex(16)
        chosen = select_sample(seed, refs, sample_size)
    else:
        # الحكمي لا يستند إلى معاملات إحصائية؛ لا تُسجَّل قيم توحي بثقة لم تُحسب (م-47)
        confidence_level, margin_of_error, size_method = None, None, ""
        sample_size = len(refs)
        chosen = [(ref, selection_hash("judgmental", ref)) for ref in refs]
    run = SamplingRun.objects.create(
        engagement=engagement,
        method=method,
        population_source=population_source,
        population_count=len(refs),
        sample_size=sample_size,
        seed=seed,
        algorithm_version=ALGORITHM_VERSION,
        confidence_level=confidence_level or None,
        margin_of_error=margin_of_error or None,
        size_method=size_method or "",
        community_filename=population_file.name,
        community_sha256=digest,
        executed_by=user,
    )
    SamplingItem.objects.bulk_create(
        [
            SamplingItem(
                run=run,
                item_ref=ref,
                selection_order=order,
                selection_hash=item_hash,
            )
            for order, (ref, item_hash) in enumerate(chosen, start=1)
        ]
    )
    record(
        "sampling_executed",
        actor=user,
        object_type="SamplingRun",
        object_id=run.id,
        engagement_id=str(engagement.id),
        method=method,
        population_count=len(refs),
        sample_size=sample_size,
        algorithm_version=ALGORITHM_VERSION,
        confidence_level=str(confidence_level) if confidence_level is not None else None,
        margin_of_error=str(margin_of_error) if margin_of_error is not None else None,
        size_method=size_method or "",
        minimum_sample_size=minimum,
    )
    return run


def verify_reproduction(run, population_file):
    """يعيد اختيار العينة من ملف المجتمع المرفوع بالبذرة المخزّنة ويقارنها بالمخزَّن (م-46).

    الملف يجب أن يطابق بصمة ملف المجتمع المسجّلة، فلا يثبت الفحص شيئاً إلا إذا أُعيد الاختيار من المجتمع نفسه
    لا من العينة المخزّنة. يعيد True عند التطابق وFalse عند الاختلاف، ويرفع ValidationError إن تعذّر الفحص.
    """
    from .models import SamplingMethod

    if run.method != SamplingMethod.STATISTICAL:
        raise ValidationError(_("إعادة الإنتاج متاحة للأسلوب الإحصائي فقط."))
    refs = parse_population(population_file)
    if compute_sha256(population_file) != run.community_sha256:
        raise ValidationError(_("الملف المرفوع لا يطابق بصمة ملف المجتمع المسجّلة لهذه العينة."))
    if len(refs) != run.population_count:
        return False
    expected = select_sample(run.seed, refs, run.sample_size)
    actual = [(item.item_ref, item.selection_hash) for item in run.items.order_by("selection_order")]
    return actual == expected
