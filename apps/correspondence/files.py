"""حفظ ملفات سجل البريد وتحقق بصمتها وسحبها (docs/specs/correspondence.md §9، PRD B11).

عمليات أولية: لا تفحص صلاحية ولا حالة قيد ولا تأخذ قفلاً؛ ذلك على outgoing.py وincoming.py وحدهما.
وكل من `store_file` و`withdraw` يكتب حدثه، فيأخذ المستدعي أقفاله كلها قبل أول نداء؛ و`store_generated` يترك حدثه لمستدعيه.
"""
import hashlib
import logging
import os

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation, ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.transaction import TransactionManagementError
from django.utils.translation import gettext as _

from apps.auditlog.service import record
from apps.core.stored_files import StoredFileGuard
from apps.correspondence.models import Classification, EntryFile, FileRole, FileWithdrawal, file_upload_to
from apps.correspondence.numbering import today
from apps.workpapers.evidence import content_type_for, validate_upload

logger = logging.getLogger(__name__)

PDF_EXTENSIONS = {".pdf"}
SCAN_EXTENSIONS = PDF_EXTENSIONS | {".png", ".jpg", ".jpeg"}

_guard = StoredFileGuard(EntryFile, logger)
discard_on_failure = _guard.discard_on_failure  # يوضع خارج `transaction.atomic` التي تحفظ الملفات


class FileIntegrityError(Exception):
    """الملف المخزَّن مفقود أو لا يطابق بصمته؛ `reason` رمز السبب لحدث التدقيق."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def uploads_open() -> bool:
    """هل يسري الاستثناء الانتقالي للرفع قبل فحص البرمجيات الخبيثة؟ يومه الأخير مسموح."""
    until = settings.CORRESPONDENCE_UPLOADS_UNTIL
    return until is not None and today() <= until


def store_file(
    entry, uploaded, *, role, actor, ip, pan_attestation, match_attested=False, report_version=None
) -> EntryFile:
    """يفحص الملف بقواعد الأدلة ويحفظه مع صفه وحدثه. يُستدعى داخل معاملة يحيط بها `discard_on_failure`."""
    _require_guarded_transaction("store_file")
    role = FileRole(role)
    if not uploads_open():
        raise ValidationError(_("رفع الملفات إلى سجل البريد متوقف لأن مدته المسموح بها غير سارية؛ راجع مدير القسم."))
    metadata = validate_upload(None, uploaded, pan_attestation)
    _check_role_type(role, metadata["original_filename"])
    row = EntryFile(
        entry=entry,
        role=role,
        original_filename=metadata["original_filename"],
        content_type=content_type_for(metadata["original_filename"]),
        size_bytes=metadata["size_bytes"],
        sha256=metadata["sha256"],
        match_attested=match_attested,
        report_version=report_version,
        uploaded_by=actor,
    )
    row.file = _guard.save(file_upload_to(row, metadata["original_filename"]), uploaded)
    with transaction.atomic():
        row.save()
        _record("correspondence_file_uploaded", row, actor, ip, size_bytes=row.size_bytes, match_attested=match_attested)
    return row


def store_generated(entry, content: bytes, *, filename, actor) -> EntryFile:
    """يحفظ ملف الكتاب الذي ولّده النظام أصلاً له، بلا مهلة رفع ولا إقرار بطاقات: نصه مفحوص وليس مرفوعاً.

    يُستدعى قبل حفظ الرقم، فالمحفِّز يرفض أصلاً لكتاب مرقّم. ولا يكتب حدثاً: يكتبه المستدعي بعد حفظ القيد،
    لأنه لا يُعدَّل صف بعد أول حدث.
    """
    _require_guarded_transaction("store_generated")
    row = EntryFile(
        entry=entry,
        role=FileRole.ORIGINAL,
        original_filename=filename,
        content_type=content_type_for(filename),
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        uploaded_by=actor,
    )
    row.file = _guard.save(file_upload_to(row, filename), ContentFile(content))
    row.save()
    return row


def active_files(entry, role=None):
    """ملفات القيد غير المسحوبة، بلا استعلام لكل ملف."""
    rows = entry.files.filter(withdrawal__isnull=True).select_related("uploaded_by", "withdrawal")
    return rows if role is None else rows.filter(role=role)


def read_verified(entry_file) -> bytes:
    """بايتات الملف بعد مطابقة بصمتها؛ وهي نفسها ما يُعرض ويُنزَّل، فلا يُقرأ القرص مرتين."""
    try:
        with default_storage.open(entry_file.file.name, "rb") as handle:
            content = handle.read()
    except FileNotFoundError as error:
        raise FileIntegrityError("file_missing") from error
    except (OSError, SuspiciousFileOperation) as error:
        raise FileIntegrityError("file_unreadable") from error
    if hashlib.sha256(content).hexdigest() != entry_file.sha256:
        raise FileIntegrityError("sha256_mismatch")
    return content


def withdraw(entry_file, reason, *, actor, ip) -> FileWithdrawal:
    """يسحب ملفاً مرفوعاً بالخطأ منطقياً؛ يبقى صفه وبايتاته. تستدعيها outgoing وincoming وحدهما.

    على المستدعي أن يمرر ملفاً أُعيدت قراءة قيده (`entry_file.entry`) بعد قفله: من تصنيفه يُقرَّر ما يُحجب من الحدث،
    فقيد قديم في الذاكرة قد يكشف اسم ملف صار «سري للغاية».
    """
    _require_transaction("withdraw")
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError(_("سبب سحب الملف إلزامي."))
    if FileWithdrawal.objects.filter(file=entry_file).exists():
        raise ValidationError(_("سُحب هذا الملف من قبل."))
    with transaction.atomic():
        withdrawal = FileWithdrawal.objects.create(file=entry_file, by=actor, reason=reason)
        _record("correspondence_file_withdrawn", entry_file, actor, ip, free_text={"reason": reason})
    return withdrawal


def record_access(event_code, entry_file, *, actor, ip, **detail):
    """حدث على ملف محفوظ: معاينة أو تنزيل أو فشل تحقق أو توليد. فشل التسجيل يمنع الملف عن المستخدم (AGENTS §5)."""
    with transaction.atomic():
        _record(event_code, entry_file, actor, ip, **detail)


def _require_transaction(caller):
    if not transaction.get_connection().in_atomic_block:
        raise TransactionManagementError(f"{caller} must run inside transaction.atomic()")


def _require_guarded_transaction(caller):
    _require_transaction(caller)
    if not _guard.is_active:
        raise RuntimeError(f"{caller} must run inside discard_on_failure()")


def _check_role_type(role, filename):
    extension = os.path.splitext(filename)[1].lower()
    if role == FileRole.ORIGINAL and extension not in PDF_EXTENSIONS:
        raise ValidationError(_("أصل الكتاب ملف PDF حصراً."))
    if role == FileRole.SIGNED and extension not in SCAN_EXTENSIONS:
        raise ValidationError(_("النسخة الموقّعة ملف PDF أو صورة."))


def _record(event_code, entry_file, actor, ip, free_text=None, **detail):
    entry = entry_file.entry
    if entry.classification != Classification.TOP_SECRET:
        # اسم الملف والسبب نص حر قد يحمل الموضوع أو الجهة
        detail.update(free_text or {}, original_filename=entry_file.original_filename)
    record(
        event_code,
        actor=actor,
        ip=ip,
        object_type="EntryFile",
        object_id=entry_file.pk,
        entry_id=str(entry.pk),
        entry_reference=entry.reference,
        role=entry_file.role,
        sha256=entry_file.sha256,
        **detail,
    )
