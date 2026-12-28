"""ما تستدعيه بقية الوحدات من سجل البريد، ولا تستورد غيره منه (docs/specs/correspondence.md §2 و§12.1).

ترتيب القفل على المستدعي: المهمة، ثم التقرير، ثم يستدعي؛ وهنا القيد فالعدّاد، ثم أول `record`.
"""
from contextlib import contextmanager

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.transaction import TransactionManagementError
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.correspondence.access import visible_entries
from apps.correspondence.commissions import (
    NEUTRAL_REFERENCE,
    commission_choices,
    commission_text,
    link_commission,
    record_commission,
    unknown_commission_message,
)
from apps.correspondence.common import entry_label, record, validate_entry
from apps.correspondence.engagement_letters import (  # noqa: F401 (تُستورد من هنا)
    CancelOutcome,
    cancellation_to_complete,
    create_end_draft,
    create_start_draft,
    engagement_cancelled,
    engagement_letters,
    log_letter_failure,
    may_request_letters,
    missing_end_letter,
    request_letter,
)
from apps.correspondence.gaps import first_results_report  # noqa: F401 (تُستورد من هنا)
from apps.correspondence.models import Direction, Entry, EntryFile, EntryParticipant, FileRole, Issuer, Kind, Status
from apps.correspondence.numbering import grant_number, may_set_opening, opening_required
from apps.correspondence.outgoing import ISSUER_TITLE, official_versions, printed_title, unset_title_message
from apps.reports.models import ReportState

# نصوص تُحفظ في القيد، فهي عربية مهما كانت لغة الواجهة
MANAGING_DIRECTOR = "السيد المدير المفوض"
CORRECTED_REASON = "صُحِّح التقرير بالنسخة {version_no}، فعاد قيده حتى رفع نسختها الموقّعة."
MAX_SUBJECT_LENGTH = Entry._meta.get_field("subject").max_length


def report_issuer_for(user) -> int:
    """رمز المُصدِر من صفة المعتمد الآن: 1 للمدير و2 لمعاونه؛ ويُرفض من لا صفة له."""
    issuer = _issuer_of(user)
    if issuer is None:
        raise ValidationError(unset_title_message())
    return issuer


def report_approver_title(issuer, department) -> str:
    """منصب المعتمد كما يُطبع في التقرير، من رمز الصفة التي اعتمد بها: للأصل رمز رقمه، وللتصحيح صفة معتمده."""
    title = _("معاون مدير %(department)s") if issuer == Issuer.DEPUTY else _("مدير %(department)s")
    return title % {"department": department}


def report_approval_problem(user) -> str | None:
    """ما يمنع هذا الحساب من اعتماد تقرير لأن رمز مُصدِره لا يُعرف، أو None."""
    return None if _issuer_of(user) else unset_title_message()


def report_issue_problem(report) -> str | None:
    """ما يمنع تقريراً معتمداً من أخذ رقمه الآن، أو None. تعرضه الصفحة قبل الضغط، ويعيد فحصه `issue_report_entry`."""
    if opening_required(Direction.OUTGOING):
        return _("لا يصدر التقرير قبل أن يضبط مدير القسم رقم افتتاح سجل الصادر.")
    if _frozen_or_current_issuer(report) is not None:
        return None
    if report.approved_by_id is None:
        return _("لا معتمد مسجّلاً لهذا التقرير، فلا يُعرف رمز مُصدِره.")
    if report.approved_by.may_hold_head_title:
        message = _("صفة معتمد التقرير %(name)s غير محددة (مدير القسم أو معاونه)؛ اطلب من مدير التطبيق ضبطها قبل الإصدار.")
    else:  # لا تُضبط صفة إلا لصاحب الدور، فالمخرج إعادته إليه أولاً
        message = _(
            "معتمد هذا التقرير %(name)s لم يعد بدور مدير القسم ومعاونه، فلا تُضبط له صفة ولا يُعرف رمز مُصدِره. "
            "اطلب من مدير التطبيق إعادة الدور إليه مؤقتاً بطلب صلاحية ثم ضبط صفته، وأصدر التقرير بعدها."
        )
    return message % {"name": report.approved_by.full_name or report.approved_by.username}


def awaits_opening_by(user) -> bool:
    """هل ينتظر سجل الصادر رقم افتتاحه من هذا الحساب نفسه؟"""
    return may_set_opening(user) and opening_required(Direction.OUTGOING)


@contextmanager
def issue_report_entry(report, *, actor, ip):
    """يمنح التقرير المعتمد رقمه التالي من سجل الصادر، ويسلّم (قيده، لحظة الإصدار) لما يكمل الإصدار داخل السياق.

    سياق لا دالة: حفظ التقرير وتوليد ملفه بالرقم يجريان بعد منحه وقبل أول حدث، لأن `record` يقفل سلسلة التدقيق
    حتى نهاية المعاملة. فيُكتب حدث القيد عند الخروج، ولا يُنسى؛ وأي خطأ في الداخل يرجع بالمعاملة كلها.
    ومن اللحظة نفسها السنة وتاريخ القيد؛ أما وقت الاعتماد فمن التقرير، وفارغ لما اعتُمد قبل حفظه.
    يُستدعى داخل معاملة قفلت المهمة ثم التقرير.
    """
    _require_transaction("issue_report_entry")
    if report.state != ReportState.APPROVED:
        raise ValidationError(_("لا يأخذ رقماً من السجل إلا تقرير معتمد لم يصدر."))
    if problem := report_issue_problem(report):
        raise ValidationError(problem)
    approver, now = report.approved_by, timezone.now()
    on = timezone.localdate(now)
    issuer = _frozen_or_current_issuer(report)
    entry = Entry(
        direction=Direction.OUTGOING,
        kind=Kind.REPORT,
        status=Status.APPROVED,
        issuer=issuer,
        addressee=MANAGING_DIRECTOR,
        subject=_subject(report),
        engagement=report.engagement,
        report=report,
        created_by=report.created_by,
        reviewed_by=report.reviewed_by,
        signatory=approver,
        signatory_name=approver.full_name,
        signatory_title=printed_title(issuer),
        approved_by=approver,
        approved_at=report.approved_at,
        year=on.year,
        dated_on=on,
    )
    validate_entry(entry, ("subject",), {})
    entry.number = grant_number(Direction.OUTGOING, on)
    entry.save()
    EntryParticipant.objects.create(entry=entry, user=report.created_by)
    yield entry, now
    # المحفوظ لا ما في الذاكرة: قيد بلا تقرير يحمل رقمه خطأ في المستدعي، فلا يُسجَّل
    if not type(report).objects.filter(pk=report.pk, official_reference=entry.reference).exists():
        raise RuntimeError("issue_report_entry: the report was not saved with the reference of its entry")
    with transaction.atomic():
        record("entry_report_issued", entry, actor, ip, report_id=str(report.pk), dated_on=on.isoformat(), issuer=issuer)


def report_corrected(report, version, *, actor, ip) -> None:
    """يعيد قيد التقرير المؤرشف إلى المفتوح حتى نسخته الموقّعة. لا أثر لتقرير بلا قيد.

    يُستدعى بعد حفظ `version` وقبل أول حدث للمستدعي. وغير المؤرشف ينتظر النسخة الجديدة من تعريف الانتظار نفسه.
    """
    _require_transaction("report_corrected")
    entry = Entry.objects.select_for_update(of=("self",)).filter(report=report, kind=Kind.REPORT).first()
    if entry is None:
        return
    returned = _was_archived_before(entry, version)
    if returned:
        entry.reopened_at = timezone.now()
        entry.reopen_reason = CORRECTED_REASON.format(version_no=version.version_no)
        entry.save()
    with transaction.atomic():
        record(
            "entry_report_corrected",
            entry,
            actor,
            ip,
            report_id=str(report.pk),
            version_no=version.version_no,
            returned_from_archive=returned,
        )


def report_entry_for(user, report):
    """قيد التقرير ومعه `is_awaiting` لمن يراه في السجل، أو None: لا يُفرَّق لغيره بين غيابه وحجبه."""
    return visible_entries(user).with_awaiting().filter(report=report, kind=Kind.REPORT).first()


def _issuer_of(user):
    title = User.objects.filter(pk=user.pk).values_list("head_title", flat=True).first()
    return next((int(issuer) for issuer, known in ISSUER_TITLE.items() if known == title), None)


def _frozen_or_current_issuer(report):
    """المجمّد عند الاعتماد، أو من صفة المعتمد الآن لما اعتُمد قبل تجميد الرمز."""
    if report.approved_issuer is not None:
        return report.approved_issuer
    return _issuer_of(report.approved_by) if report.approved_by_id else None


def _subject(report):
    with translation.override("ar"):
        kind = report.get_report_type_display()
    if report.engagement_id is None:
        about = report.period_year
    else:  # العنوان المطبوع في الملف: المجمّد عند الاعتماد إن وُجد
        frozen = (report.approved_content or {}).get("engagement") or {}
        about = frozen.get("title_ar") or report.engagement.title_ar
    return f"{kind} — {about}"[:MAX_SUBJECT_LENGTH]


def _was_archived_before(entry, version):
    """هل كان القيد مؤرشفاً قبل حفظ `version`؟ بعده ينتظر نسخته الموقّعة فلا يعود `is_archived` يجيب."""
    if not entry.is_from_previous_year or entry.reopened_at is not None or entry.status != Status.ISSUED:
        return False
    previous = official_versions(entry).filter(version_no__lt=version.version_no).order_by("-version_no").first()
    return EntryFile.objects.filter(
        entry=entry, role=FileRole.SIGNED, report_version=previous, withdrawal__isnull=True
    ).exists()


def _require_transaction(caller):
    if not transaction.get_connection().in_atomic_block:
        raise TransactionManagementError(f"{caller} must run inside transaction.atomic()")
