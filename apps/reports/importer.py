import csv
import pathlib
import zipfile
from collections.abc import Sequence
from datetime import date as date_cls
from datetime import datetime
from io import BytesIO, TextIOWrapper

from django.core.exceptions import ValidationError
from django.core.files.base import File
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from apps.auditlog.service import record
from apps.engagements.models import Engagement
from apps.findings.models import (
    Finding,
    FindingType,
    Impact,
    Likelihood,
    RiskCategory,
    RootCauseCategory,
    Source,
    Status,
    allow_historical_import,
)
from apps.reports.models import ImportState, ReportImportBatch

IMPORT_MAX_FILE_SIZE = 10 * 1024 * 1024
IMPORT_MAX_ROWS = 5000
# حدود فك ضغط XLSX (م-44): مجموع الأحجام المفكوكة المعلنة وعدد الأجزاء؛ zipfile لا يفك أكثر من الحجم المعلن.
IMPORT_MAX_UNCOMPRESSED_SIZE = 100 * 1024 * 1024
IMPORT_MAX_ZIP_MEMBERS = 1000
_XML_PROLOG_SCAN_LIMIT = 64 * 1024


_TEMPLATE_COLUMN_SOURCES = [
    ("engagement_number", gettext_noop("رقم المهمة")),
    ("finding_number", gettext_noop("رقم الملاحظة")),
    ("title_ar", gettext_noop("عنوان الملاحظة")),
    ("statement", gettext_noop("الواقع")),
    ("cause", gettext_noop("السبب")),
    ("effect", gettext_noop("الأثر")),
    ("recommendation_summary", gettext_noop("التوصية")),
    ("finding_type", gettext_noop("نوع الملاحظة (design_deficiency/operating_deficiency)")),
    ("likelihood", gettext_noop("الاحتمالية (confirmed/likely/possible/unlikely/rare)")),
    ("impact", gettext_noop("الأثر (severe/high/medium/minor/negligible)")),
    ("source", gettext_noop("المصدر (internal_audit/regulatory_report/external_auditor)")),
    ("risk_category", gettext_noop("فئة الخطر (regulatory_compliance/aml_ctf/infosec/...)")),
    ("status", gettext_noop("الحالة (draft/approved/sent_to_auditee/awaiting_response/responded/in_treatment/closed)")),
    ("opened_at", gettext_noop("تاريخ الفتح (yyyy-mm-dd)")),
    ("closed_at", gettext_noop("تاريخ الإغلاق (اتركه فارغًا إن لم تُغلق)")),
    ("is_repeat", gettext_noop("متكررة (yes/no)")),
    ("root_cause_category", gettext_noop("تصنيف السبب الجذري (individuals/procedures/systems/governance)")),
]


class _TemplateColumns(Sequence):
    """أعمدة القالب: (المفتاح، التسمية) تُترجم عند كل قراءة بلغة الطلب الجارية (ن-17)، لا عند استيراد الوحدة."""

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        key, source = _TEMPLATE_COLUMN_SOURCES[index]
        return key, gettext(source)

    def __len__(self):
        return len(_TEMPLATE_COLUMN_SOURCES)


TEMPLATE_COLUMNS = _TemplateColumns()


def _label_to_key():
    """مطابقة رأس الملف: يُقبل القالب بالعربية (لغة المصدر) أو بلغة الواجهة الجارية."""
    mapping = {}
    for key, source in _TEMPLATE_COLUMN_SOURCES:
        mapping[source.strip()] = key
        mapping[gettext(source).strip()] = key
    return mapping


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


def _unreadable():
    return ValidationError(_("تعذّرت قراءة الملف — قد يكون تالفاً أو بصيغة غير مدعومة."))


def _read_limited(file_or_path):
    """يُقرأ الملف حتى الحد فقط (م-44): الحجم المعلن يُفحص قبل القراءة، والقراءة لا تتجاوز الحد بايتاً واحداً."""
    size = getattr(file_or_path, "size", None)
    if size is not None and size > IMPORT_MAX_FILE_SIZE:
        raise ValidationError(_("حجم الملف يتجاوز الحد المسموح للاستيراد."))
    try:
        content = file_or_path.read(IMPORT_MAX_FILE_SIZE + 1)
    except TypeError:
        # كائن ملف لا يقبل حجماً للقراءة (غير مألوف): يُقرأ ثم يُفحص حجمه.
        content = file_or_path.read()
    if len(content) > IMPORT_MAX_FILE_SIZE:
        raise ValidationError(_("حجم الملف يتجاوز الحد المسموح للاستيراد."))
    return content


def _xml_prolog_declares_dtd(member):
    """هل يسبق العنصرَ الجذر إعلانُ DOCTYPE/ENTITY؟ ملفات Excel لا تحويه، فوجوده محاولة توسيع كيانات (م-44)."""
    head = member.read(_XML_PROLOG_SCAN_LIMIT)
    index = 0
    while True:
        index = head.find(b"<", index)
        if index == -1 or index + 1 >= len(head):
            # لا عنصر جذر ضمن حد الفحص: ملف غير مألوف يُرفض.
            return bool(head.strip())
        marker = head[index + 1 : index + 2]
        if marker == b"?":
            index = head.find(b"?>", index)
        elif head.startswith(b"<!--", index):
            index = head.find(b"-->", index)
        elif marker == b"!":
            return True
        else:
            return False
        if index == -1:
            return True


def _check_xlsx_container(content):
    """فحص حاوية XLSX قبل openpyxl (م-44): حدود فك الضغط ورفض DTD في أجزاء XML."""
    try:
        archive = zipfile.ZipFile(BytesIO(content))
    except (zipfile.BadZipFile, ValueError):
        raise _unreadable()
    with archive:
        members = archive.infolist()
        if len(members) > IMPORT_MAX_ZIP_MEMBERS:
            raise ValidationError(_("حجم الملف يتجاوز الحد المسموح للاستيراد."))
        if sum(member.file_size for member in members) > IMPORT_MAX_UNCOMPRESSED_SIZE:
            raise ValidationError(_("حجم الملف يتجاوز الحد المسموح للاستيراد."))
        for member in members:
            if not member.filename.lower().endswith((".xml", ".rels", ".vml")):
                continue
            try:
                with archive.open(member) as handle:
                    if _xml_prolog_declares_dtd(handle):
                        raise _unreadable()
            except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError):
                raise _unreadable()


def _read_rows(file_or_path):
    import openpyxl

    def _csv_rows(content):
        try:
            reader = csv.reader(TextIOWrapper(BytesIO(content), encoding="utf-8-sig", errors="strict"))
            rows = []
            for row in reader:
                if not row:
                    continue
                rows.append(row)
                if len(rows) > IMPORT_MAX_ROWS + 1:
                    break
        except (UnicodeDecodeError, csv.Error):
            # ترميز غير UTF-8 أو حقل يتجاوز حد csv: رسالة مفهومة بدل خطأ 500 (م-44).
            raise _unreadable()
        if not rows:
            raise ValidationError(_("الملف فارغ — لا توجد أعمدة للاستيراد."))
        return rows

    def _xlsx_cells(content):
        _check_xlsx_container(content)
        try:
            # read_only يقرأ الصفوف تدفقاً دون تحميل الورقة كاملة في الذاكرة (م-44).
            workbook = openpyxl.load_workbook(BytesIO(content), data_only=True, read_only=True)
        except ValidationError:
            raise
        except Exception:
            raise _unreadable()
        try:
            sheet = workbook.active
            if sheet is None:
                raise _unreadable()
            cells = []
            for row in sheet.iter_rows(values_only=True):
                cells.append(row)
                if len(cells) > IMPORT_MAX_ROWS + 1:
                    break
        except ValidationError:
            raise
        except Exception:
            raise _unreadable()
        finally:
            workbook.close()
        if not cells:
            raise ValidationError(_("الملف فارغ — لا توجد أعمدة للاستيراد."))
        return cells

    if not hasattr(file_or_path, "read"):
        raise ValidationError(_("يجب تمرير ملف مرفوع للقراءة — لا تُقبل مسارات نظام الملفات."))
    content = _read_limited(file_or_path)
    name = getattr(file_or_path, "name", "")
    if str(name).lower().endswith(".csv"):
        rows = _csv_rows(content)
        header, data = rows[0], rows[1:]
    else:
        cells = _xlsx_cells(content)
        header = list(cells[0])
        data = [list(row) for row in cells[1:]]
    labels = [str(label).strip() if label is not None else "" for label in header]
    key_by_label = _label_to_key()
    found_keys = {key_by_label[label] for label in labels if label in key_by_label}
    if found_keys != {key for key, _source in _TEMPLATE_COLUMN_SOURCES}:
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
    if closed is not None and value("status") and value("status") != Status.CLOSED:
        # تناقض (م-45): تاريخ إغلاق لملاحظة غير مغلقة يُفسد مؤشرات الإغلاق.
        errors.append(_("تاريخ الإغلاق لا يُقبل لملاحظة غير مغلقة."))
    if opened is not None and closed is not None and closed < opened:
        errors.append(_("تاريخ الإغلاق يسبق تاريخ الفتح."))
    if value("is_repeat") and value("is_repeat").lower() not in ("yes", "no", "true", "false"):
        errors.append(_("حقل المتكررة يقبل yes/no فقط."))
    root_cause_code = value("root_cause_category").lower()
    if not root_cause_code:
        errors.append(_("تصنيف السبب الجذري مطلوب."))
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
    batch = None
    try:
        # الدفعة وملفها المصدري وحدث المعاينة في معاملة واحدة (ع-01).
        with transaction.atomic():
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
    except Exception:
        # الملف المكتوب على التخزين لا يتراجع مع المعاملة: يُزال حتى لا يبقى ملف يتيم بلا دفعة.
        if batch is not None and batch.source_file.name:
            batch.source_file.storage.delete(batch.source_file.name)
        raise
    return batch, parsed


def _aware_day(value):
    """منتصف ليل اليوم بمنطقة المشروع الزمنية (م-45)، لا بالمنطقة المفعّلة للطلب الجاري."""
    if value is None:
        return None
    return timezone.make_aware(datetime.combine(value, datetime.min.time()), timezone.get_default_timezone())


def _row_error(item, errors):
    text = " ".join(str(message) for message in errors)
    return ValidationError(
        _("الصف %(row)s (%(key)s) يخالف قواعد الملاحظة: %(errors)s")
        % {"row": item["row_index"], "key": item["source_key"], "errors": text}
    )


def _create_imported_finding(item, data, status, opened_at, closed_at, root_cause, committed_by):
    """إنشاء ملاحظة مستوردة عبر Finding.save()/full_clean() (ع-11)، لا bulk_create.

    تُنشأ مسودةً بمسار الحفظ الكامل (المهمة غير منتهية، الحقول المشتقة، الحجز الرقابي، clean())،
    ثم تُختم حالتها وتواريخها التاريخية بعد التحقق الكامل من الحالة النهائية (full_clean مع قيود CHECK)،
    لأن الحالة التاريخية بلغتها الملاحظة خارج النظام فلا تمرّ بمصفوفة الانتقالات.
    """
    instance = Finding(
        engagement=item["engagement"],
        prepared_by=committed_by,
        root_cause_category=root_cause,
        historically_imported=status == Status.APPROVED,
        **data,
    )
    try:
        instance._refresh_derived()
        instance.full_clean()
        instance.save()
        stamp = {}
        if status != instance.status:
            stamp["status"] = status
        if closed_at is not None:
            stamp["closed_at"] = closed_at
        if opened_at is not None:
            stamp["opened_at"] = opened_at
        for field, value in stamp.items():
            setattr(instance, field, value)
        instance.full_clean()
    except ValidationError as exc:
        raise _row_error(item, exc.messages) from exc
    if stamp:
        Finding.objects.filter(pk=instance.pk).update(**stamp)
    return instance


_UPDATE_AUDIT_EXTRA = ("severity", "appetite_level", "standard_closure_days")


def _update_imported_finding(item, finding, data, status, closed_at, root_cause):
    """تحديث ملاحظة قائمة عبر full_clean()/save() (ع-11): مصفوفة الانتقالات وقواعد الإغلاق والحجز الرقابي سارية."""
    fields = list(data) + ["status", "root_cause_category"]
    if closed_at is not None:
        fields.append("closed_at")
    set_historical = status == Status.APPROVED and finding.approved_by_id is None
    if set_historical:
        fields.append("historically_imported")
    fields.extend(_UPDATE_AUDIT_EXTRA)
    old_values = {field: getattr(finding, field) for field in fields}
    for field, value in data.items():
        setattr(finding, field, value)
    finding.status = status
    finding.root_cause_category = root_cause
    if closed_at is not None:
        finding.closed_at = closed_at
    if set_historical:
        finding.historically_imported = True
    if (
        finding.likelihood != old_values["likelihood"]
        or finding.impact != old_values["impact"]
        or finding.risk_category != old_values["risk_category"]
    ):
        finding._refresh_derived()
    try:
        finding.full_clean()
        finding.save()
    except ValidationError as exc:
        raise _row_error(item, exc.messages) from exc
    new_values = {field: getattr(finding, field) for field in fields}
    return (
        {key: _jsonable(value) for key, value in old_values.items()},
        {key: _jsonable(value) for key, value in new_values.items()},
    )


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
        # أحداث الصفوف تُجمَّع وتُكتب بعد معالجة كل الصفوف (م-52): record() يأخذ قفل سلسلة السجل الاستشاري
        # حتى نهاية المعاملة، فكتابته مع أول صف كانت توقف كل كتابة في السجل (بما فيها الدخول) طوال الاستيراد.
        pending_events = []
        for item in parsed:
            data = dict(item["data"])
            status = data.pop("status")
            opened_at = _aware_day(data.pop("opened_at"))
            closed_at = _aware_day(data.pop("closed_at"))
            root_cause_code = data.pop("root_cause_category")
            root_cause = RootCauseCategory.objects.get(code=root_cause_code)
            # يُطابَق المحذوف منطقياً أيضاً كي لا يُحدَّث أو يُعاد إحياؤه عبر الاستيراد (ع-11).
            finding = (
                Finding.objects.select_for_update()
                .filter(engagement=item["engagement"], finding_number=data["finding_number"])
                .first()
            )
            if finding is not None and finding.is_deleted:
                raise _row_error(item, [_("الصف يطابق ملاحظة ملغاة منطقياً؛ لا تُحدَّث عبر الاستيراد.")])
            if finding is None:
                instance = _create_imported_finding(
                    item, data, status, opened_at, closed_at, root_cause, committed_by
                )
                created += 1
                pending_events.append(
                    (
                        "report_import_finding_created",
                        dict(
                            object_type="findings.Finding",
                            object_id=instance.pk,
                            target=instance.finding_number,
                            engagement_number=item["engagement"].engagement_number,
                            batch_id=str(locked.pk),
                            historically_imported=instance.historically_imported,
                            root_cause_category=root_cause_code,
                            **data,
                        ),
                    )
                )
            else:
                old_values, new_values = _update_imported_finding(
                    item, finding, data, status, closed_at, root_cause
                )
                updated += 1
                pending_events.append(
                    (
                        "report_import_finding_updated",
                        dict(
                            object_type="findings.Finding",
                            object_id=finding.pk,
                            target=finding.finding_number,
                            engagement_number=item["engagement"].engagement_number,
                            batch_id=str(locked.pk),
                            old=old_values,
                            new=new_values,
                        ),
                    )
                )
        for event_code, detail in pending_events:
            record(event_code, actor=committed_by, ip=actor_ip, **detail)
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
    with transaction.atomic():
        locked = ReportImportBatch.objects.select_for_update().get(pk=batch.pk)
        if locked.state != ImportState.PREVIEWED:
            raise ValidationError(_("لا يمكن رفض دفعة غير مُعايَنة."))
        locked.state = ImportState.REJECTED
        locked.save(update_fields=["state"])
        record(
            "report_import_rejected",
            actor=rejected_by,
            ip=actor_ip,
            object_type="reports.ReportImportBatch",
            object_id=locked.pk,
        )
    batch.state = locked.state
