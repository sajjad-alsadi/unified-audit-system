"""خدمات تحليل المعاملات الدورية (M8-04) — D-16."""

import csv
import hashlib
from datetime import datetime, time as time_cls
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from io import BytesIO, StringIO
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.auditlog.service import record
from apps.workpapers.evidence import (
    OoxmlScanFailed,
    compute_sha256,
    contains_pan,
    decode_text_bytes,
    extract_ooxml_text,
    mask_pans,
)

MAX_TXN_FILE_BYTES = 10 * 1024 * 1024
MAX_TXN_ROWS = 100_000
TXN_COLUMNS = ("seq", "reference", "occurred_at", "amount", "description")
TXN_HEADER_LABELS = {
    "seq": ("seq", "التسلسل"),
    "reference": ("reference", "المرجع"),
    "occurred_at": ("occurred_at", "وقت المعاملة"),
    "amount": ("amount", "المبلغ"),
    "description": ("description", "الوصف"),
}
# حدود حقول TxnRecord (م-49): القيم الأطول أو خارج المدى خطأ صف مرقّم لا خطأ قاعدة بيانات.
MAX_REFERENCE_LENGTH = 200
MAX_SEQ = 2_147_483_647
AMOUNT_QUANTUM = Decimal("0.01")
MAX_AMOUNT_ABS = Decimal("1000000000000")  # max_digits=14 و decimal_places=2 ← 12 خانة صحيحة


def _read_txn_rows(uploaded_file):
    name = (uploaded_file.name or "").lower()
    extension = name[name.rfind("."):] if "." in name else ""
    if extension not in (".csv", ".xlsx"):
        raise ValidationError(_("ملف المعاملات يجب أن يكون csv أو xlsx."))
    if uploaded_file.size > MAX_TXN_FILE_BYTES:
        raise ValidationError(_("حجم الملف يتجاوز الحد المسموح (10 ميغابايت)."))
    if extension == ".xlsx":
        head = uploaded_file.read(8)
        uploaded_file.seek(0)
        if not head.startswith(b"PK\x03\x04"):
            raise ValidationError(_("محتوى الملف لا يطابق امتداده."))
    content = uploaded_file.read()
    uploaded_file.seek(0)
    if extension == ".csv":
        try:
            text = decode_text_bytes(content)
        except UnicodeDecodeError as error:  # UTF-16 مبتور
            raise ValidationError(_("تعذّرت قراءة ملف csv — قد يكون تالفاً أو بصيغة غير مدعومة.")) from error
        if contains_pan(text):
            raise ValidationError(
                _("الملف يحوي رقم بطاقة كاملاً صالحاً (Luhn) — مرفوض قبل أي حفظ.")
            )
        # م-49: نحلل النص المفكوك نفسه (utf-8-sig ثم cp1256 الافتراضي في Excel العربي) بدل إعادة فكه بـ utf-8.
        try:
            rows = [row for row in csv.reader(StringIO(text)) if row]
        except csv.Error as error:
            raise ValidationError(_("تعذّرت قراءة ملف csv — قد يكون تالفاً أو بصيغة غير مدعومة.")) from error
    else:
        try:
            sheet_text = extract_ooxml_text(uploaded_file)
        except OoxmlScanFailed as error:
            raise ValidationError(_("تعذّرت قراءة ملف xlsx — قد يكون مضغوطاً بشكل زائد.")) from error
        if contains_pan(sheet_text):
            raise ValidationError(
                _("الملف يحوي رقم بطاقة كاملاً صالحاً (Luhn) — مرفوض قبل أي حفظ.")
            )
        import openpyxl

        try:
            workbook = openpyxl.load_workbook(BytesIO(content), data_only=True, read_only=True)
        except Exception as error:
            raise ValidationError(_("تعذّرت قراءة ملف xlsx — قد يكون تالفاً أو بصيغة غير مدعومة.")) from error
        rows = [list(row) for row in workbook.active.iter_rows(values_only=True) if any(v not in (None, "") for v in row)]
    if not rows:
        raise ValidationError(_("ملف المعاملات فارغ."))
    return rows


def _parse_occurred_at(value):
    if value in (None, ""):
        raise ValidationError(_("وقت المعاملة مطلوب بصيغة yyyy-mm-dd hh:mm."))
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if text.count("T") == 1:
            text = text.replace("T", " ", 1)
        try:
            parsed = datetime.strptime(text, "%Y-%m-%d %H:%M")
        except ValueError as error:
            raise ValidationError(_("وقت المعاملة مطلوب بصيغة yyyy-mm-dd hh:mm.")) from error
    if timezone.is_naive(parsed):
        from .models import DEFAULT_TZ_NAME

        parsed = parsed.replace(tzinfo=ZoneInfo(DEFAULT_TZ_NAME))
    return parsed


def _parse_amount(value):
    """م-49: Decimal مع رفض nan/inf والقيم خارج دقة الحقل، وتقريب نصف للأعلى إلى خانتين."""
    try:
        amount = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None, _("المبلغ يجب أن يكون رقماً.")
    if not amount.is_finite():
        return None, _("المبلغ يجب أن يكون رقماً.")
    if abs(amount) >= MAX_AMOUNT_ABS:
        return None, _("المبلغ خارج المدى المسموح.")
    amount = amount.quantize(AMOUNT_QUANTUM, rounding=ROUND_HALF_UP)
    if abs(amount) >= MAX_AMOUNT_ABS:
        return None, _("المبلغ خارج المدى المسموح.")
    return float(amount), None


def _parse_seq(value):
    """م-49: التسلسل عدد صحيح غير سالب ضمن مدى الحقل."""
    if value in (None, ""):
        return None, None
    try:
        if isinstance(value, float):
            if not value.is_integer():
                raise ValueError
            value = int(value)
        seq = int(str(value).strip())
    except (TypeError, ValueError, OverflowError):
        return None, _("التسلسل يجب أن يكون رقماً.")
    if not 0 <= seq <= MAX_SEQ:
        return None, _("التسلسل خارج المدى المسموح.")
    return seq, None


def parse_txn_rows(uploaded_file):
    rows = _read_txn_rows(uploaded_file)
    header = [str(value).strip() for value in rows[0]]
    label_to_key = {}
    for key, labels in TXN_HEADER_LABELS.items():
        for label in labels:
            if label in header:
                label_to_key[key] = header.index(label)
    missing = [key for key in ("reference", "occurred_at", "amount") if key not in label_to_key]
    if missing:
        raise ValidationError(_("الأعمدة الإلزامية غائبة: %(cols)s.") % {"cols": ", ".join(missing)})
    parsed = []
    for index, row in enumerate(rows[1:], start=1):
        if len(parsed) > MAX_TXN_ROWS:
            raise ValidationError(_("عدد صفوف المعاملات يتجاوز الحد المسموح."))
        errors = []

        def cell(key):
            column = label_to_key.get(key)
            value = row[column] if column is not None and column < len(row) else None
            return value

        reference = str(cell("reference") or "").strip()
        if not reference:
            errors.append(_("المرجع مطلوب."))
        elif len(reference) > MAX_REFERENCE_LENGTH:
            errors.append(_("المرجع أطول من %(max)s حرفاً.") % {"max": MAX_REFERENCE_LENGTH})
        try:
            occurred_at = _parse_occurred_at(cell("occurred_at"))
        except ValidationError as exc:
            occurred_at = None
            errors.append(str(exc))
        amount_raw = cell("amount")
        if amount_raw in (None, ""):
            amount = None
            errors.append(_("المبلغ مطلوب."))
        else:
            amount, amount_error = _parse_amount(amount_raw)
            if amount_error:
                errors.append(amount_error)
        seq, seq_error = _parse_seq(cell("seq"))
        if seq_error:
            errors.append(seq_error)
        description = mask_pans(str(cell("description") or "").strip())[:300]
        if len(parsed) >= MAX_TXN_ROWS:
            raise ValidationError(_("عدد صفوف المعاملات يتجاوز الحد المسموح."))
        parsed.append(
            {
                "row_index": index,
                "errors": errors,
                "warnings": [],
                "data": {
                    "seq": seq,
                    "reference": reference,
                    "occurred_at": occurred_at.isoformat() if occurred_at else None,
                    "amount": amount,
                    "description": description,
                },
            }
        )
    if not parsed:
        raise ValidationError(_("لا توجد صفوف معاملات بعد صف العناوين."))
    return parsed


def _natural_key(reference, occurred_at, amount):
    """مفتاح الصف الطبيعي كما في قيد txn_record_unique_natural_key (المهمة ضمنية)."""
    if isinstance(occurred_at, str):
        occurred_at = datetime.fromisoformat(occurred_at)
    return (
        reference,
        occurred_at.astimezone(ZoneInfo("UTC")),
        Decimal(str(amount)).quantize(AMOUNT_QUANTUM),
    )


def _flag_exact_duplicates(engagement, parsed):
    """م-48: يعلّم الصف المطابق تماماً لصف سابق في الملف أو لسجل ملتزَم سابقاً في المهمة.

    الصف المكرر ليس خطأً يمنع الالتزام بل تحذير ظاهر في المعاينة؛ لا يُدرج سجلاً ثانياً (القيد
    الفريد يمنعه) لكنه يُحتسب في قاعدة تكرار المرجع.
    """
    from .models import TxnRecord

    valid = [row for row in parsed if not row["errors"]]
    references = sorted({row["data"]["reference"] for row in valid})
    existing = set()
    for start in range(0, len(references), 500):
        chunk = references[start:start + 500]
        for reference, occurred_at, amount in TxnRecord.objects.filter(
            engagement=engagement, reference__in=chunk
        ).values_list("reference", "occurred_at", "amount"):
            existing.add(_natural_key(reference, occurred_at, amount))
    seen = {}
    for row in valid:
        data = row["data"]
        key = _natural_key(data["reference"], data["occurred_at"], data["amount"])
        if key in existing:
            row["duplicate"] = True
            row["warnings"].append(_("معاملة مطابقة تماماً لسجل ملتزَم سابقاً في المهمة — لن تُدرج مرة ثانية."))
        elif key in seen:
            row["duplicate"] = True
            row["warnings"].append(
                _("معاملة مطابقة تماماً للصف %(row)s — تُحتسب في قاعدة تكرار المرجع ولا تُدرج مرة ثانية.")
                % {"row": seen[key]}
            )
        else:
            seen[key] = row["row_index"]


@transaction.atomic
def preview_batch(engagement, uploaded_file, created_by):
    from .models import TxnBatch, TxnBatchState

    if not isinstance(uploaded_file, UploadedFile) or not hasattr(uploaded_file, "read"):
        raise ValidationError(_("يجب تمرير ملف معاملات مرفوع."))
    parsed = parse_txn_rows(uploaded_file)
    digest = compute_sha256(uploaded_file)
    if TxnBatch.objects.filter(engagement=engagement, file_sha256=digest).exists():
        raise ValidationError(_("نُفِّذت معاينة سابقة لنفس الملف لهذه المهمة — الاستيراد idempotent."))
    _flag_exact_duplicates(engagement, parsed)

    batch = TxnBatch.objects.create(
        engagement=engagement,
        source_filename=uploaded_file.name,
        file_sha256=digest,
        state=TxnBatchState.PREVIEWED,
        rows_total=len(parsed),
        rows_ok=sum(1 for item in parsed if not item["errors"]),
        rows_failed=sum(1 for item in parsed if item["errors"]),
        parsed_rows=parsed,
        created_by=created_by,
    )
    record(
        "txn_import_previewed",
        actor=created_by,
        object_type="txn_analysis.TxnBatch",
        object_id=batch.id,
        engagement_id=str(engagement.id),
        rows_total=batch.rows_total,
        rows_ok=batch.rows_ok,
        rows_failed=batch.rows_failed,
    )
    return batch


def _enabled_rules():
    from .models import TxnRule

    enabled = {}
    for rule in TxnRule.objects.filter(is_enabled=True).order_by("code", "-version_no"):
        enabled.setdefault(rule.code, rule)
    return enabled


def _run_rules(batch, reference_counts):
    """reference_counts: عدد ظهور كل مرجع في صفوف الملف، بما فيها المكررة تماماً التي لم تُدرج (م-48)."""
    from .models import SuggestedExemption, TxnRule

    rules = _enabled_rules()
    exemptions = []
    records = list(batch.records.all())
    ordered = sorted(
        [r for r in records if r.seq is not None],
        key=lambda r: (r.occurred_at, r.reference),
    )
    previous_seq = None
    for record_ in records:
        rule = rules.get("duplicate_reference")
        if rule and reference_counts.get(record_.reference, 0) > 1:
            exemptions.append(
                SuggestedExemption(
                    batch=batch,
                    record=record_,
                    rule_code="duplicate_reference",
                    rule_version=rule.version_no,
                    detail=_("المرجع مكرر %(count)s مرات في الدفعة.") % {"count": reference_counts[record_.reference]},
                )
            )
        rule = rules.get("amount_threshold")
        if rule and rule.amount_threshold is not None and record_.amount > rule.amount_threshold:
            exemptions.append(
                SuggestedExemption(
                    batch=batch,
                    record=record_,
                    rule_code="amount_threshold",
                    rule_version=rule.version_no,
                    detail=_("المبلغ تجاوز الحد %(limit)s.") % {"limit": rule.amount_threshold},
                )
            )
        rule = rules.get("outside_hours")
        if rule:
            tz = ZoneInfo(rule.timezone_name)
            local = record_.occurred_at.astimezone(tz)
            weekend = {int(day) for day in rule.weekend_days.split(",") if day.strip().isdigit()}
            start = rule.business_start or time_cls(8, 0)
            end = rule.business_end or time_cls(17, 0)
            if local.weekday() in weekend or not (start <= local.time() < end):
                exemptions.append(
                    SuggestedExemption(
                        batch=batch,
                        record=record_,
                        rule_code="outside_hours",
                        rule_version=rule.version_no,
                        detail=_("خارج أوقات العمل حسب توقيت %(tz)s.") % {"tz": rule.timezone_name},
                    )
                )
        rule = rules.get("sequence_gap")
        if rule and record_.seq is not None:
            if previous_seq is not None and record_.seq != previous_seq + 1:
                exemptions.append(
                    SuggestedExemption(
                        batch=batch,
                        record=record_,
                        rule_code="sequence_gap",
                        rule_version=rule.version_no,
                        detail=_("فجوة في التسلسل بعد %(prev)s.") % {"prev": previous_seq},
                    )
                )
            previous_seq = record_.seq
    SuggestedExemption.objects.bulk_create(exemptions, batch_size=1000, ignore_conflicts=True)
    return len(exemptions)


@transaction.atomic
def commit_batch(batch, committed_by):
    from .models import TxnBatch, TxnBatchState, TxnRecord

    locked = TxnBatch.objects.select_for_update().get(pk=batch.pk)
    if locked.state != TxnBatchState.PREVIEWED:
        raise ValidationError(_("لا يمكن الالتزام إلا بدفعة مُعايَنة."))
    if locked.rows_failed:
        raise ValidationError(_("لا يمكن الالتزام بصفوف فاشلة — صحّح الملف ثم أعد المعاينة."))
    reference_counts = {}
    to_create = []
    for row in locked.parsed_rows:
        data = row["data"]
        reference_counts[data["reference"]] = reference_counts.get(data["reference"], 0) + 1
        if row.get("duplicate"):
            continue
        to_create.append(
            TxnRecord(
                batch=locked,
                engagement=locked.engagement,
                seq=data["seq"],
                reference=data["reference"],
                occurred_at=data["occurred_at"],
                amount=data["amount"],
                description=data["description"],
            )
        )
    # م-48: ignore_conflicts يغطي سجلاً التُزم في دفعة أخرى بين المعاينة والالتزام؛ العدد الفعلي من القاعدة.
    TxnRecord.objects.bulk_create(to_create, batch_size=1000, ignore_conflicts=True)
    created = TxnRecord.objects.filter(batch=locked).count()
    duplicates_skipped = len(locked.parsed_rows) - created
    locked.state = TxnBatchState.COMMITTED
    locked.committed_by = committed_by
    locked.committed_at = timezone.now()
    # م-51: بعد الالتزام صارت الصفوف سجلات TxnRecord؛ يبقى من بيانات المعاينة ما لم يُدرج (التحذيرات) فقط
    locked.parsed_rows = [row for row in locked.parsed_rows if row.get("warnings")]
    locked.save(update_fields=["state", "committed_by", "committed_at", "parsed_rows"])
    exemptions_count = _run_rules(locked, reference_counts)
    record(
        "txn_import_committed",
        actor=committed_by,
        object_type="txn_analysis.TxnBatch",
        object_id=locked.id,
        engagement_id=str(locked.engagement.id),
        records_created=created,
        exemptions_suggested=exemptions_count,
        duplicate_rows_skipped=duplicates_skipped,
    )
    return created, exemptions_count


RULE_PARAM_FIELDS = ("amount_threshold", "business_start", "business_end", "weekend_days", "timezone_name")


def _clean_rule_params(params):
    """م-50: يتحقق من معاملات القاعدة ويرجّع القيم المُدخلة فقط (الفارغ يعني الوراثة من الأم أو الافتراضي)."""
    from zoneinfo import ZoneInfoNotFoundError

    cleaned = {}
    for field in RULE_PARAM_FIELDS:
        raw = (params or {}).get(field)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        value = raw.strip() if isinstance(raw, str) else raw
        if field == "amount_threshold":
            try:
                amount = Decimal(str(value))
            except (InvalidOperation, ValueError):
                amount = None
            if amount is None or not amount.is_finite() or amount < 0 or amount >= MAX_AMOUNT_ABS:
                raise ValidationError(_("حد المبلغ يجب أن يكون رقماً غير سالب ضمن المدى المسموح."))
            cleaned[field] = amount.quantize(AMOUNT_QUANTUM, rounding=ROUND_HALF_UP)
        elif field in ("business_start", "business_end"):
            if isinstance(value, time_cls):
                cleaned[field] = value
                continue
            try:
                cleaned[field] = time_cls.fromisoformat(str(value))
            except ValueError as error:
                raise ValidationError(_("وقت العمل يجب أن يكون بصيغة hh:mm.")) from error
        elif field == "weekend_days":
            parts = [part.strip() for part in str(value).split(",") if part.strip()]
            if not parts or any(not part.isdigit() or int(part) > 6 for part in parts):
                raise ValidationError(_("أيام العطلة أرقام من 0 إلى 6 مفصولة بفاصلة."))
            cleaned[field] = ",".join(str(day) for day in sorted({int(part) for part in parts}))
        else:
            try:
                ZoneInfo(str(value))
            except (ZoneInfoNotFoundError, ValueError, TypeError) as error:
                raise ValidationError(_("التوقيت غير معروف — استخدم اسماً مثل Asia/Baghdad.")) from error
            cleaned[field] = str(value)
    return cleaned


def rule_parameters(rule):
    """معاملات القاعدة بصيغة قابلة للتسلسل لتفاصيل حدث التدقيق."""
    def _time(value):
        return value.strftime("%H:%M") if isinstance(value, time_cls) else (str(value)[:5] if value else None)

    amount = rule.amount_threshold
    return {
        "amount_threshold": str(Decimal(str(amount)).quantize(AMOUNT_QUANTUM)) if amount is not None else None,
        "business_start": _time(rule.business_start),
        "business_end": _time(rule.business_end),
        "weekend_days": rule.weekend_days,
        "timezone_name": rule.timezone_name,
    }


@transaction.atomic
def create_rule_version(code, creator, *, parent=None, params=None):
    """م-50: ينشئ إصدار قاعدة بكل معاملاته في خطوة واحدة ويسجّلها كاملة داخل المعاملة نفسها.

    - مع الأم: إصدار جديد من قاعدة معتمدة، والمعامل الفارغ يرث قيمة الأم.
    - بلا أم: أول إصدار لرمز لا قاعدة له بعد، بالقيم الافتراضية للمعامل الفارغ.
    الإصدار الجديد معطّل وغير معتمد حتى يعتمده غير منشئه.
    """
    from .models import DEFAULT_TZ_NAME, DEFAULT_WEEKEND_DAYS, TxnRule, TxnRuleCode

    if code not in TxnRuleCode.values:
        raise ValidationError(_("رمز القاعدة غير معروف."))
    cleaned = _clean_rule_params(params)
    existing = list(TxnRule.objects.select_for_update().filter(code=code))
    if parent is not None:
        parent = next((rule for rule in existing if rule.pk == parent.pk), None)
        if parent is None:
            raise ValidationError(_("الإصدار الأم غير موجود لهذه القاعدة."))
        if parent.approved_by_id is None:
            raise ValidationError(_("لا يُشتق إصدار جديد إلا من قاعدة معتمدة."))
        fields = {field: getattr(parent, field) for field in RULE_PARAM_FIELDS}
        version_no = max(rule.version_no for rule in existing) + 1
    else:
        if existing:
            raise ValidationError(_("القاعدة موجودة — أي تعديل يعني إصداراً جديداً من القاعدة المعتمدة."))
        fields = {
            "amount_threshold": None,
            "business_start": None,
            "business_end": None,
            "weekend_days": DEFAULT_WEEKEND_DAYS,
            "timezone_name": DEFAULT_TZ_NAME,
        }
        version_no = 1
    fields.update(cleaned)
    start, end = fields["business_start"], fields["business_end"]
    if start is not None and end is not None and start >= end:
        raise ValidationError(_("بداية أوقات العمل يجب أن تسبق نهايتها."))
    rule = TxnRule.objects.create(
        code=code, version_no=version_no, is_enabled=False, created_by=creator, **fields
    )
    record(
        "txn_rule_version_created",
        actor=creator,
        object_type="txn_analysis.TxnRule",
        object_id=rule.id,
        code=rule.code,
        version_no=rule.version_no,
        parent_version=parent.version_no if parent is not None else None,
        parameters=rule_parameters(rule),
    )
    return rule


def new_rule_version(previous, creator, params=None):
    return create_rule_version(previous.code, creator, parent=previous, params=params)


@transaction.atomic
def approve_rule(rule, approver):
    from .models import TxnRule

    locked = TxnRule.objects.select_for_update().get(pk=rule.pk)
    if locked.approved_by_id is not None:
        raise ValidationError(_("القاعدة معتمدة مسبقاً."))
    if locked.created_by_id is not None and locked.created_by_id == approver.id:
        raise ValidationError(_("لا يعتمد المنشئ قاعدته."))
    locked.approved_by = approver
    locked.approved_at = timezone.now()
    locked.is_enabled = True
    locked.save(update_fields=["approved_by", "approved_at", "is_enabled"])
    record(
        "txn_rule_approved",
        actor=approver,
        object_type="txn_analysis.TxnRule",
        object_id=locked.id,
        code=locked.code,
        version_no=locked.version_no,
        parameters=rule_parameters(locked),
    )
    rule.refresh_from_db()
    return rule


@transaction.atomic
def disable_rule(rule, actor):
    from .models import TxnRule

    if rule.approved_by_id is None:
        raise ValidationError(_("القاعدة غير معتمدة أصلًا."))
    rule.is_enabled = False
    rule.save(update_fields=["is_enabled"])
    record(
        "txn_rule_disabled",
        actor=actor,
        object_type="txn_analysis.TxnRule",
        object_id=rule.id,
        code=rule.code,
        version_no=rule.version_no,
    )
    return rule


CLASSIFICATION_FIELDS = ("finding_type", "likelihood", "impact", "risk_category", "root_cause_category")


@transaction.atomic
def convert_exemption(exemption, user, *, classification):
    """يحوّل استثناءً مقترحاً إلى ملاحظة مسودة بتصنيف أدخله المستخدم صراحة (ع-08).

    - قواعد الكتابة على الملاحظات: صلاحية finding.write ونطاق الكتابة على المهمة ومهمة غير منتهية.
    - قفل صف الاستثناء ورفض المحوَّل مسبقاً: الضغط المزدوج لا ينشئ ملاحظتين.
    - لا قيم افتراضية للتقييم: الخطورة تُشتق من الاحتمالية × الأثر المختارين.
    - حدث التدقيق داخل المعاملة نفسها (فشل مغلق).
    """
    from django.core.exceptions import PermissionDenied

    from apps.engagements.access import engagement_for_write
    from apps.findings.models import Finding, RootCauseCategory, Source, Status

    from .models import SuggestedExemption

    if not user.has_permission("finding.write"):
        raise PermissionDenied
    locked = SuggestedExemption.objects.select_for_update().get(pk=exemption.pk)
    engagement = engagement_for_write(user, locked.record.engagement_id)
    if locked.converted_finding_id is not None:
        raise ValidationError(_("الاستثناء محوَّل مسبقاً إلى ملاحظة مسودة."))
    classification = classification or {}
    if any(not classification.get(field) for field in CLASSIFICATION_FIELDS):
        raise ValidationError(_("يرجى تصحيح الأخطاء أدناه."))
    root_cause = classification["root_cause_category"]
    if not RootCauseCategory.selectable().filter(pk=root_cause.pk).exists():
        raise ValidationError(_("تصنيف «غير مصنف» للسجلات التاريخية فقط — اختر تصنيفاً مرجعياً حقيقياً."))
    finding = Finding(
        engagement=engagement,
        prepared_by=user,
        title_ar=_("استثناء مقترح: %(rule)s — %(ref)s")
        % {"rule": locked.get_rule_code_display(), "ref": locked.record.reference},
        statement=_("استثناء مقترح من تحليل المعاملات الدورية: %(detail)s") % {"detail": locked.detail},
        cause=_("مخرج قاعدة آلية %(code)s v%(version)s — يتطلب تدقيقاً بشرياً.")
        % {"code": locked.rule_code, "version": locked.rule_version},
        effect=_(
            "استثناء آلي دون تأكيد بشري: مخالفة محتملة لقاعدة التحليل v%(version)s "
            "تستدعي تقييم الأثر قبل اعتماد أي معالجة."
        )
        % {"version": locked.rule_version},
        recommendation_summary=_("مراجعة الاستثناء وتحديد المعالجة."),
        finding_type=classification["finding_type"],
        likelihood=classification["likelihood"],
        impact=classification["impact"],
        source=Source.INTERNAL_AUDIT,
        risk_category=classification["risk_category"],
        root_cause_category=root_cause,
    )
    finding._refresh_derived()
    finding.status = Status.DRAFT
    finding.save()
    locked.converted_finding = finding
    locked.save(update_fields=["converted_finding"])
    record(
        "txn_exemption_converted",
        actor=user,
        object_type="txn_analysis.SuggestedExemption",
        object_id=locked.id,
        finding_id=str(finding.pk),
    )
    exemption.converted_finding = finding
    return finding
