"""خدمات أداة العينات (M8-03) — D-15: بلا افتراضيات إحصائية مثبتة."""

import csv
import hashlib
import secrets
from io import BytesIO, TextIOWrapper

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
        rows = [row for row in csv.reader(TextIOWrapper(BytesIO(content), encoding="utf-8-sig")) if row]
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
    if method == SamplingMethod.STATISTICAL:
        if confidence_level in (None, "") or margin_of_error in (None, "") or not size_method:
            raise ValidationError(
                _("قيم مستوى الثقة وهامش الخطأ وطريقة الحجم إدخال صريح إلزامي (D-15).")
            )
        try:
            sample_size = int(sample_size)
        except (TypeError, ValueError) as error:
            raise ValidationError(_("حجم العينة يجب أن يكون رقماً.")) from error
        seed = secrets.token_hex(16)
        chosen = select_sample(seed, refs, sample_size)
    else:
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
    )
    return run
