import csv
import pathlib
from datetime import date as date_cls
from datetime import datetime
from io import BytesIO, TextIOWrapper

from django.core.exceptions import ValidationError
from django.core.files.base import File
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.auditlog.service import record
from apps.engagements.models import Engagement
from apps.findings.models import (
    RISK_CATEGORY_APPETITE,
    STANDARD_CLOSURE_DAYS,
    Finding,
    FindingType,
    Impact,
    Likelihood,
    RiskCategory,
    RootCauseCategory,
    Source,
    Status,
    allow_historical_import,
    compute_severity,
)
from apps.reports.models import ImportState, ReportImportBatch

IMPORT_MAX_FILE_SIZE = 10 * 1024 * 1024
IMPORT_MAX_ROWS = 5000


TEMPLATE_COLUMNS = [
    ("engagement_number", _("رقم المهمة")),
    ("finding_number", _("رقم الملاحظة")),
    ("title_ar", _("عنوان الملاحظة")),
    ("statement", _("الواقع")),
    ("cause", _("السبب")),
    ("effect", _("الأثر")),
    ("recommendation_summary", _("التوصية")),
    ("finding_type", _("نوع الملاحظة (design_deficiency/operating_deficiency)")),
    ("likelihood", _("الاحتمالية (confirmed/likely/possible/unlikely/rare)")),
    ("impact", _("الأثر (severe/high/medium/minor/negligible)")),
    ("source", _("المصدر (internal_audit/regulatory_report/external_auditor)")),
    ("risk_category", _("فئة الخطر (regulatory_compliance/aml_ctf/infosec/...)")),
    ("status", _("الحالة (draft/approved/sent_to_auditee/awaiting_response/responded/in_treatment/closed)")),
    ("opened_at", _("تاريخ الفتح (yyyy-mm-dd)")),
    ("closed_at", _("تاريخ الإغلاق (اتركه فارغًا إن لم تُغلق)")),
    ("is_repeat", _("متكررة (yes/no)")),
    ("root_cause_category", _("تصنيف السبب الجذري (individuals/procedures/systems/governance)")),
]


def write_template(path, fmt="xlsx"):
    if fmt == "csv":
        with open(path, "w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow([label for _, label in TEMPLATE_COLUMNS])
        return path
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "الملاحظات"
    sheet.append([label for _, label in TEMPLATE_COLUMNS])
    workbook.save(path)
    return path


def _jsonable(value):
    if isinstance(value, (datetime, date_cls)):
        return value.isoformat()
    if hasattr(value, "pk"):
        return str(value.pk)
    return value


def _parse_date(value):
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date_cls):
        return value
    return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()


def _read_rows(file_or_path):
    import openpyxl

    def _check_size(content):
        if len(content) > IMPORT_MAX_FILE_SIZE:
            raise ValidationError(_("حجم الملف يتجاوز الحد المسموح للاستيراد."))

    def _csv_rows(content):
        _check_size(content)
        rows = list(csv.reader(TextIOWrapper(BytesIO(content), encoding="utf-8-sig")))
        rows = [row for row in rows if row]
        if not rows:
            raise ValidationError(_("الملف فارغ — لا توجد أعمدة للاستيراد."))
        return rows

    def _xlsx_cells(content, source):
        _check_size(content)
        try:
            workbook = openpyxl.load_workbook(source, data_only=True)
        except ValidationError:
            raise
        except Exception:
            raise ValidationError(_("تعذّرت قراءة الملف — قد يكون تالفاً أو بصيغة غير مدعومة."))
        sheet = workbook.active
        cells = list(sheet.iter_rows(values_only=True))
        if not cells:
            raise ValidationError(_("الملف فارغ — لا توجد أعمدة للاستيراد."))
        return cells

    if not hasattr(file_or_path, "read"):
        raise ValidationError(_("يجب تمرير ملف مرفوع للقراءة — لا تُقبل مسارات نظام الملفات."))
    content = file_or_path.read()
    name = getattr(file_or_path, "name", "")
    if str(name).lower().endswith(".csv"):
        rows = _csv_rows(content)
        header, data = rows[0], rows[1:]
    else:
        cells = _xlsx_cells(content, BytesIO(content))
        header = list(cells[0])
        data = [list(row) for row in cells[1:]]
    labels = [str(label).strip() for label in header]
    key_by_label = {str(label).strip(): key for key, label in TEMPLATE_COLUMNS}
    if not set(key_by_label).issubset(set(labels)):
        raise ValidationError(_("القالب غير صالح — استخدم القالب القياسي دون تعديل الأعمدة."))
    rows = []
    for row in data:
        record_dict = {}
        for index, label in enumerate(labels):
            key = key_by_label.get(label)
            if key is not None:
                record_dict[key] = row[index] if index < len(row) else None
        rows.append(record_dict)
    return rows, labels


def _validate_row(row, index):
    errors = []
    def value(key):
        raw = row.get(key)
        return str(raw).strip() if raw not in (None, "") else ""

    engagement_number = value("engagement_number")
    finding_number = value("finding_number")
    if not engagement_number:
        errors.append(_("رقم المهمة مطلوب."))
    if not finding_number:
        errors.append(_("رقم الملاحظة مطلوب."))
    if not value("title_ar"):
        errors.append(_("عنوان الملاحظة مطلوب."))
    if value("finding_type") not in FindingType.values:
        errors.append(_("نوع الملاحظة غير معروف."))
    if value("likelihood") not in Likelihood.values:
        errors.append(_("الاحتمالية غير معروفة."))
    if value("impact") not in Impact.values:
        errors.append(_("الأثر غير معروف."))
    if value("source") not in Source.values:
        errors.append(_("المصدر غير معروف."))
    if value("risk_category") not in RiskCategory.values:
        errors.append(_("فئة الخطر غير معروفة."))
    if value("status") not in Status.values:
        errors.append(_("الحالة غير معروفة."))
    opened = None
    try:
        opened = _parse_date(row.get("opened_at"))
        if opened is None:
            errors.append(_("تاريخ الفتح مطلوب بصيغة yyyy-mm-dd."))
    except ValueError:
        errors.append(_("تاريخ الفتح غير صالح بصيغة yyyy-mm-dd."))
    closed = None
    try:
        closed = _parse_date(row.get("closed_at"))
    except ValueError:
        errors.append(_("تاريخ الإغلاق غير صالح بصيغة yyyy-mm-dd."))
    if value("status") == Status.CLOSED and closed is None:
        errors.append(_("تاريخ الإغلاق مطلوب للملاحظة المغلقة."))
    if value("is_repeat") and value("is_repeat").lower() not in ("yes", "no", "true", "false"):
        errors.append(_("حقل المتكررة يقبل yes/no فقط."))
    root_cause_code = value("root_cause_category").lower()
    if not root_cause_code:
        errors.append(_("تصنيف السبب الجذري مطلوب (M7-01)."))
    elif not RootCauseCategory.selectable().filter(code=root_cause_code).exists():
        errors.append(_("تصنيف السبب الجذري غير معروف (individuals/procedures/systems/governance)."))
    engagement = None
    if engagement_number:
        engagement = Engagement.objects.filter(engagement_number=engagement_number).first()
        if engagement is None:
            errors.append(_("المهمة غير موجودة."))
    return {
        "row_index": index + 1,
        "source_key": f"{engagement_number}/{finding_number}",
        "engagement": engagement,
        "errors": errors,
        "data": {
            "finding_number": finding_number,
            "title_ar": value("title_ar"),
            "statement": value("statement"),
            "cause": value("cause"),
            "effect": value("effect"),
            "recommendation_summary": value("recommendation_summary"),
            "finding_type": value("finding_type"),
            "likelihood": value("likelihood"),
            "impact": value("impact"),
            "source": value("source"),
            "risk_category": value("risk_category"),
            "status": value("status"),
            "opened_at": opened,
            "closed_at": closed,
            "is_repeat": value("is_repeat").lower() in ("yes", "true"),
            "root_cause_category": root_cause_code,
        },
    }


def parse_file(file_or_path):
    raw_rows, _labels = _read_rows(file_or_path)
    if len(raw_rows) > IMPORT_MAX_ROWS:
        raise ValidationError(
            _("عدد صفوف الاستيراد يتجاوز الحد المسموح (%(limit)s صف).") % {"limit": IMPORT_MAX_ROWS}
        )
    return [_validate_row(raw_row, index) for index, raw_row in enumerate(raw_rows)]


def _serialize_parsed(parsed):
    rows = []
    for item in parsed:
        data = dict(item["data"])
        for key in ("opened_at", "closed_at"):
            if data.get(key) is not None:
                data[key] = data[key].isoformat()
        rows.append(
            {
                "row_index": item["row_index"],
                "source_key": item["source_key"],
                "engagement_number": item["engagement"].engagement_number if item["engagement"] else None,
                "errors": item["errors"],
                "data": data,
            }
        )
    return rows


def rows_from_batch(batch):
    if batch.parsed_rows:
        parsed = []
        for row in batch.parsed_rows:
            data = dict(row["data"])
            for key in ("opened_at", "closed_at"):
                if data.get(key):
                    data[key] = _parse_date(data[key])
            parsed.append(
                {
                    "row_index": row["row_index"],
                    "source_key": row["source_key"],
                    "engagement": Engagement.objects.filter(
                        engagement_number=row["engagement_number"]
                    ).first(),
                    "errors": list(row["errors"]),
                    "data": data,
                }
            )
        return parsed
    return parse_file(batch.source_file) if batch.source_file else []


def preview_batch(file_or_path, created_by, actor_ip=None):
    if not hasattr(file_or_path, "read"):
        raise ValidationError(
            _("يجب تمرير ملف مرفوع للقراءة — لا تُقبل مسارات نظام الملفات.")
        )
    parsed = parse_file(file_or_path)
    batch = ReportImportBatch.objects.create(
        created_by=created_by,
        state=ImportState.PREVIEWED,
        rows_total=len(parsed),
        rows_ok=sum(1 for item in parsed if not item["errors"]),
        rows_failed=sum(1 for item in parsed if item["errors"]),
        parsed_rows=_serialize_parsed(parsed),
    )
    name = str(getattr(file_or_path, "name", ""))
    suffix = pathlib.Path(name).suffix if name else ".csv"
    if hasattr(file_or_path, "seek"):
        file_or_path.seek(0)
        batch.source_file.save(f"import_{batch.pk}{suffix}", File(file_or_path), save=False)
        batch.save(update_fields=["source_file"])
    elif hasattr(file_or_path, "read"):
        batch.source_file.save(f"import_{batch.pk}{suffix}", File(BytesIO(file_or_path.read())), save=False)
        batch.save(update_fields=["source_file"])
    record(
        "report_import_previewed",
        actor=created_by,
        ip=actor_ip,
        object_type="reports.ReportImportBatch",
        object_id=batch.pk,
        rows_total=batch.rows_total,
        rows_ok=batch.rows_ok,
        rows_failed=batch.rows_failed,
    )
    return batch, parsed


def commit_batch(batch, committed_by, actor_ip=None):
    with transaction.atomic(), allow_historical_import():
        locked = ReportImportBatch.objects.select_for_update().get(pk=batch.pk)
        if locked.state != ImportState.PREVIEWED:
            raise ValidationError(_("لا يمكن الالتزام إلا بدفعة مُعايَنة."))
        if locked.rows_failed:
            raise ValidationError(_("لا يمكن الالتزام بصفوف فاشلة — صحّح الملف ثم أعد المعاينة."))
        parsed = rows_from_batch(locked)
        seen_keys = set()
        for item in parsed:
            source_key = item["source_key"]
            if source_key in seen_keys:
                raise ValidationError(
                    _("رقم الملاحظة مكرر داخل الدفعة: %(key)s.") % {"key": source_key}
                )
            seen_keys.add(source_key)
        created = 0
        updated = 0
        for item in parsed:
            data = dict(item["data"])
            status = data.pop("status")
            opened_at = data.pop("opened_at")
            closed_at = data.pop("closed_at")
            root_cause_code = data.pop("root_cause_category")
            root_cause = RootCauseCategory.objects.get(code=root_cause_code)
            finding = Finding.objects.filter(
                engagement=item["engagement"], finding_number=data["finding_number"]
            ).first()
            if finding is None:
                instance = Finding(
                    engagement=item["engagement"],
                    prepared_by=committed_by,
                    root_cause_category=root_cause,
                    **data,
                )
                instance._refresh_derived()
                instance.status = status
                instance.closed_at = closed_at
                if status == Status.APPROVED:
                    instance.historically_imported = True
                Finding.objects.bulk_create([instance])
                historical = {}
                if opened_at is not None:
                    historical["opened_at"] = opened_at
                if closed_at is not None:
                    historical["closed_at"] = closed_at
                if historical:
                    Finding.objects.filter(pk=instance.pk).update(**historical)
                created += 1
                record(
                    "report_import_finding_created",
                    actor=committed_by,
                    ip=actor_ip,
                    object_type="findings.Finding",
                    object_id=instance.pk,
                    target=instance.finding_number,
                    engagement_number=item["engagement"].engagement_number,
                    batch_id=str(locked.pk),
                    historically_imported=instance.historically_imported,
                    root_cause_category=root_cause_code,
                    **data,
                )
            else:
                changes = dict(data)
                changes["status"] = status
                changes["root_cause_category"] = root_cause
                if closed_at is not None:
                    changes["closed_at"] = closed_at
                if status == Status.APPROVED and finding.approved_by_id is None:
                    changes["historically_imported"] = True
                severity = compute_severity(data["likelihood"], data["impact"])
                changes["severity"] = severity
                changes["appetite_level"] = RISK_CATEGORY_APPETITE[data["risk_category"]]
                changes["standard_closure_days"] = STANDARD_CLOSURE_DAYS[severity]
                old_values = {
                    field: getattr(finding, field)
                    for field in changes
                }
                Finding.objects.filter(pk=finding.pk).update(**changes)
                updated += 1
                record(
                    "report_import_finding_updated",
                    actor=committed_by,
                    ip=actor_ip,
                    object_type="findings.Finding",
                    object_id=finding.pk,
                    target=finding.finding_number,
                    engagement_number=item["engagement"].engagement_number,
                    batch_id=str(locked.pk),
                    old={key: _jsonable(value) for key, value in old_values.items()},
                    new={key: _jsonable(value) for key, value in changes.items()},
                )
        locked.state = ImportState.COMMITTED
        locked.committed_by = committed_by
        locked.committed_at = timezone.now()
        locked.save(update_fields=["state", "committed_by", "committed_at"])
        batch.state = locked.state
        record(
            "report_import_committed",
            actor=committed_by,
            ip=actor_ip,
            object_type="reports.ReportImportBatch",
            object_id=locked.pk,
            created=created,
            updated=updated,
        )
        return created, updated


def reject_batch(batch, rejected_by, actor_ip=None):
    if batch.state != ImportState.PREVIEWED:
        raise ValidationError(_("لا يمكن رفض دفعة غير مُعايَنة."))
    batch.state = ImportState.REJECTED
    batch.save(update_fields=["state"])
    record(
        "report_import_rejected",
        actor=rejected_by,
        ip=actor_ip,
        object_type="reports.ReportImportBatch",
        object_id=batch.pk,
    )
