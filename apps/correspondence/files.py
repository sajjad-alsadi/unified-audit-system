"""حفظ ملفات سجل البريد وتحقق بصمتها وسحبها (docs/specs/correspondence.md §9، PRD B11).

عمليات أولية: لا تفحص صلاحية ولا حالة قيد ولا تأخذ قفلاً؛ ذلك على outgoing.py وincoming.py وحدهما.
وكل من `store_file` و`withdraw` يكتب حدثه، فيأخذ المستدعي أقفاله كلها قبل أول نداء.
"""
import hashlib
import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation, ValidationError
from django.core.files.storage import default_storage
from django.db import OperationalError, transaction
from django.db.transaction import TransactionManagementError
from django.utils.translation import gettext as _

from apps.auditlog.service import record
from apps.correspondence.models import Classification, EntryFile, FileRole, FileWithdrawal, file_upload_to
from apps.correspondence.numbering import today
from apps.workpapers.evidence import content_type_for, validate_upload

logger = logging.getLogger(__name__)

PDF_EXTENSIONS = {".pdf"}
SCAN_EXTENSIONS = PDF_EXTENSIONS | {".png", ".jpg", ".jpeg"}

# أسماء ما كُتب داخل أقرب `discard_on_failure`؛ None خارجه
_written = ContextVar("correspondence_written_files", default=None)


class _WrittenNames(list):
    """أسماء الملفات المكتوبة، ومعها اتصال القاعدة الذي كُتبت صفوفها به."""

    connection = None


class FileIntegrityError(Exception):
    """الملف المخزَّن مفقود أو لا يطابق بصمته؛ `reason` رمز السبب لحدث التدقيق."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def uploads_open() -> bool:
    """هل يسري الاستثناء الانتقالي للرفع قبل فحص البرمجيات الخبيثة؟ يومه الأخير مسموح."""
    until = settings.CORRESPONDENCE_UPLOADS_UNTIL
    return until is not None and today() <= until


@contextmanager
def discard_on_failure():
    """يحذف ما كُتب داخله وتراجع صفه إن فشل ما بداخله، ثم يعيد رفع الخطأ نفسه.

    الخطأ لا يعني التراجع: خطاف `on_commit` يعمل بعد COMMIT وقبل الخروج من المعاملة، فإن رفع خطأً مرّ من هنا
    والصفوف محفوظة. لذلك يُسأل الجدول عن كل ملف، وما لم تُعرف نتيجته يبقى: الملف اليتيم يُنظَّف، والمفقود لا يُستعاد.
    وأسماء السياق المتداخل الباقية تنتقل إلى الخارجي، فإن تراجعت معاملته حُذفت معها.

    يوضع خارج `transaction.atomic` التي تحفظ الملفات. ولا يغطي قتل العملية (SIGKILL) أو انقطاع الخادم بين
    الكتابة وCOMMIT: يبقى ملف يتيم بلا صف، كما في رفع الأدلة.
    """
    outer = _written.get()
    names = _WrittenNames()
    token = _written.set(names)
    try:
        yield names
    except BaseException:  # ومنه SystemExit عند مهلة العامل
        _discard_rolled_back(names)
        raise
    finally:
        _written.reset(token)
        if outer is not None:
            outer.extend(names)
            outer.connection = outer.connection or names.connection


def store_file(
    entry, uploaded, *, role, actor, ip, pan_attestation, match_attested=False, report_version=None
) -> EntryFile:
    """يفحص الملف بقواعد الأدلة ويحفظه مع صفه وحدثه. يُستدعى داخل معاملة يحيط بها `discard_on_failure`."""
    _require_transaction("store_file")
    written = _written.get()
    if written is None:
        raise RuntimeError("store_file must run inside discard_on_failure()")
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
    name = file_upload_to(row, metadata["original_filename"])
    # يُسجَّل الاسم قبل الكتابة، فيُزال أيضاً ملف انقطعت كتابته
    written.connection = transaction.get_connection().connection
    written.append(name)
    written[-1] = row.file = default_storage.save(name, uploaded)
    with transaction.atomic():
        row.save()
        _record("correspondence_file_uploaded", row, actor, ip, size_bytes=row.size_bytes, match_attested=match_attested)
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
    """حدث معاينة أو تنزيل أو فشل تحقق. فشل التسجيل يمنع الملف عن المستخدم (AGENTS §5)."""
    with transaction.atomic():
        _record(event_code, entry_file, actor, ip, **detail)


def _require_transaction(caller):
    if not transaction.get_connection().in_atomic_block:
        raise TransactionManagementError(f"{caller} must run inside transaction.atomic()")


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


def _discard_rolled_back(names):
    """يحذف ما لا صف له ويُخرجه من القائمة، ولا يرفع خطأً يحجب الأصلي. الأسماء عشوائية بلا بيانات فتصلح للسجل."""
    if not names:
        return
    try:
        # انقطاع الاتصال أثناء COMMIT: يعيد Django الاتصال، وقد لا يرى الاتصال الجديد الصف بعد
        if transaction.get_connection().connection is not names.connection:
            raise OperationalError("connection lost: the commit outcome is unknown")
        saved = set(EntryFile.objects.filter(file__in=names).values_list("file", flat=True))
    except Exception:
        logger.exception("correspondence: outcome unknown, files kept: %s", names)
        return
    for name in [name for name in names if name not in saved]:
        try:
            default_storage.delete(name)
        except Exception:
            logger.exception("correspondence: failed to delete uncommitted file %s", name)
        else:
            names.remove(name)
