"""خدمات تحليل المعاملات الدورية (M8-04) — D-16."""

import csv
import hashlib
import re
from datetime import datetime, time as time_cls
from io import BytesIO, TextIOWrapper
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
PAN_MASK_RE = re.compile(r"\d(?:[ -]?\d){12,18}")
SEPARATORS_RE = re.compile(r"[ -]")


def mask_pans(text):
    """تقنيع كل متتالية رقمية بطول 13–19 (أول 6/آخر 4) قبل أي حفظ."""

    def _mask(match):
        digits = SEPARATORS_RE.sub("", match.group())
        if not 13 <= len(digits) <= 19:
            return match.group()
        return f"{digits[:6]}******{digits[-4:]}"

    return PAN_MASK_RE.sub(_mask, text)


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
        text = decode_text_bytes(content)
        if contains_pan(text):
            raise ValidationError(
                _("الملف يحوي رقم بطاقة كاملاً صالحاً (Luhn) — مرفوض قبل أي حفظ.")
            )
        rows = [
            row
            for row in csv.reader(TextIOWrapper(BytesIO(content), encoding="utf-8-sig"))
            if row
        ]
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
        text = str(value).strip().replace("T", " ")
        try:
            parsed = datetime.strptime(text[:16], "%Y-%m-%d %H:%M")
        except ValueError as error:
            raise ValidationError(_("وقت المعاملة مطلوب بصيغة yyyy-mm-dd hh:mm.")) from error
    if timezone.is_naive(parsed):
        from .models import DEFAULT_TZ_NAME

        parsed = parsed.replace(tzinfo=ZoneInfo(DEFAULT_TZ_NAME))
    return parsed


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
            try:
                amount = round(float(str(amount_raw).replace(",", "")), 2)
            except ValueError:
                amount = None
                errors.append(_("المبلغ يجب أن يكون رقماً."))
        seq_raw = cell("seq")
        try:
            seq = int(seq_raw) if seq_raw not in (None, "") else None
        except (TypeError, ValueError):
            seq = None
            errors.append(_("التسلسل يجب أن يكون رقماً."))
        description = mask_pans(str(cell("description") or "").strip())[:300]
        if len(parsed) >= MAX_TXN_ROWS:
            raise ValidationError(_("عدد صفوف المعاملات يتجاوز الحد المسموح."))
        parsed.append(
            {
                "row_index": index,
                "errors": errors,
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


@transaction.atomic
def preview_batch(engagement, uploaded_file, created_by):
    from .models import TxnBatch, TxnBatchState

    if not isinstance(uploaded_file, UploadedFile) or not hasattr(uploaded_file, "read"):
        raise ValidationError(_("يجب تمرير ملف معاملات مرفوع."))
    parsed = parse_txn_rows(uploaded_file)
    digest = compute_sha256(uploaded_file)
    if TxnBatch.objects.filter(engagement=engagement, file_sha256=digest).exists():
        raise ValidationError(_("نُفِّذت معاينة سابقة لنفس الملف لهذه المهمة — الاستيراد idempotent."))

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


def _run_rules(batch):
    from .models import SuggestedExemption, TxnRule

    rules = _enabled_rules()
    exemptions = []
    records = list(batch.records.all())
    seen_refs = {}
    for record_ in records:
        seen_refs.setdefault(record_.reference, []).append(record_)
    ordered = sorted(
        [r for r in records if r.seq is not None],
        key=lambda r: (r.occurred_at, r.reference),
    )
    previous_seq = None
    for record_ in records:
        rule = rules.get("duplicate_reference")
        if rule and len(seen_refs[record_.reference]) > 1:
            exemptions.append(
                SuggestedExemption(
                    batch=batch,
                    record=record_,
                    rule_code="duplicate_reference",
                    rule_version=rule.version_no,
                    detail=_("المرجع مكرر %(count)s مرات في الدفعة.") % {"count": len(seen_refs[record_.reference])},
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
    SuggestedExemption.objects.bulk_create(exemptions, ignore_conflicts=True)
    return len(exemptions)


@transaction.atomic
def commit_batch(batch, committed_by):
    from .models import TxnBatch, TxnBatchState, TxnRecord

    locked = TxnBatch.objects.select_for_update().get(pk=batch.pk)
    if locked.state != TxnBatchState.PREVIEWED:
        raise ValidationError(_("لا يمكن الالتزام إلا بدفعة مُعايَنة."))
    if locked.rows_failed:
        raise ValidationError(_("لا يمكن الالتزام بصفوف فاشلة — صحّح الملف ثم أعد المعاينة."))
    created = 0
    for row in locked.parsed_rows:
        data = row["data"]
        TxnRecord.objects.create(
            batch=locked,
            engagement=locked.engagement,
            seq=data["seq"],
            reference=data["reference"],
            occurred_at=data["occurred_at"],
            amount=data["amount"],
            description=data["description"],
        )
        created += 1
    locked.state = TxnBatchState.COMMITTED
    locked.committed_by = committed_by
    locked.committed_at = timezone.now()
    locked.save(update_fields=["state", "committed_by", "committed_at"])
    exemptions_count = _run_rules(locked)
    record(
        "txn_import_committed",
        actor=committed_by,
        object_type="txn_analysis.TxnBatch",
        object_id=locked.id,
        engagement_id=str(locked.engagement.id),
        records_created=created,
        exemptions_suggested=exemptions_count,
    )
    return created, exemptions_count


@transaction.atomic
def new_rule_version(previous, creator):
    from .models import TxnRule

    if previous.approved_by_id is None:
        raise ValidationError(_("لا يُشتق إصدار جديد إلا من قاعدة معتمدة."))
    next_version = (
        TxnRule.objects.filter(code=previous.code).order_by("-version_no").first().version_no + 1
    )
    rule = TxnRule.objects.create(
        code=previous.code,
        version_no=next_version,
        amount_threshold=previous.amount_threshold,
        business_start=previous.business_start,
        business_end=previous.business_end,
        weekend_days=previous.weekend_days,
        timezone_name=previous.timezone_name,
        is_enabled=False,
        created_by=creator,
    )
    record(
        "txn_rule_version_created",
        actor=creator,
        object_type="txn_analysis.TxnRule",
        object_id=rule.id,
        code=rule.code,
        version_no=rule.version_no,
    )
    return rule


@transaction.atomic
def approve_rule(rule, approver):
    from .models import TxnRule

    if rule.approved_by_id is not None:
        raise ValidationError(_("القاعدة معتمدة مسبقاً."))
    if rule.created_by_id is not None and rule.created_by_id == approver.id:
        raise ValidationError(_("لا يعتمد المنشئ قاعدته (D-16)."))
    rule.approved_by = approver
    rule.approved_at = timezone.now()
    rule.is_enabled = True
    rule.save(update_fields=["approved_by", "approved_at", "is_enabled"])
    record(
        "txn_rule_approved",
        actor=approver,
        object_type="txn_analysis.TxnRule",
        object_id=rule.id,
        code=rule.code,
        version_no=rule.version_no,
    )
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


@transaction.atomic
def convert_exemption(exemption, user):
    from apps.findings.models import (
        Finding,
        Impact,
        Likelihood,
        RiskCategory,
        RootCauseCategory,
        Severity,
        Source,
        Status,
    )

    if exemption.converted_finding_id is not None:
        raise ValidationError(_("الاستثناء محوَّل مسبقاً إلى ملاحظة مسودة."))
    root_cause = RootCauseCategory.selectable().first()
    if root_cause is None:
        raise ValidationError(_("لا توجد تصنيفات أسباب جذرية مرجعية مفعّلة."))
    finding = Finding(
        engagement=exemption.record.engagement,
        prepared_by=user,
        title_ar=_("استثناء مقترح: %(rule)s — %(ref)s")
        % {"rule": exemption.get_rule_code_display(), "ref": exemption.record.reference},
        statement=_("استثناء مقترح من تحليل المعاملات الدورية: %(detail)s") % {"detail": exemption.detail},
        cause=_("مخرج قاعدة آلية %(code)s v%(version)s — يتطلب تدقيقاً بشرياً.")
        % {"code": exemption.rule_code, "version": exemption.rule_version},
        effect=_(
            "استثناء آلي دون تأكيد بشري: مخالفة محتملة لقاعدة التحليل v%(version)s "
            "تستدعي تقييم الأثر قبل اعتماد أي معالجة."
        )
        % {"version": exemption.rule_version},
        recommendation_summary=_("مراجعة الاستثناء وتحديد المعالجة."),
        finding_type="operating_deficiency",
        likelihood=Likelihood.POSSIBLE,
        impact=Impact.MEDIUM,
        source=Source.INTERNAL_AUDIT,
        risk_category=RiskCategory.BUSINESS_CONTINUITY,
        root_cause_category=root_cause,
        severity=Severity.MEDIUM,
    )
    finding._refresh_derived()
    finding.status = Status.DRAFT
    finding.save()
    exemption.converted_finding = finding
    exemption.save(update_fields=["converted_finding"])
    record(
        "txn_exemption_converted",
        actor=user,
        object_type="txn_analysis.SuggestedExemption",
        object_id=exemption.id,
        finding_id=str(finding.pk),
    )
    return finding
