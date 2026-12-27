"""كتب المهمة: مسودتا البدء والانتهاء، ومعالجة إلغاء المهمة، وأزرارها، وتبويب «المراسلات» (docs/specs/correspondence.md §6).

شرط الإنشاء والزر `gaps.letter_needed`، وجود الكتاب فيه من الواقع لا مما يراه المستخدم. والرفض رسالة عامة واحدة، فلا يُستدل بها على كتاب محجوب.
ترتيب القفل: المهمة، ثم كتاب البدء، ثم قيد التقرير وكتابا الإلغاء والانتهاء، ثم العدّاد، ثم أول `record`.
"""
import traceback
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy

from apps.accounts.eligibility import register_scope
from apps.correspondence.access import linkable_engagements, visible_entries
from apps.correspondence.commissions import locked_starts_first
from apps.correspondence.gaps import CANCELLATION, END, START, first_results_report, letter_needed, needed_letter
from apps.correspondence.models import SIGNABLE_STATUSES, UNNUMBERED_STATUSES, Entry, GapDismissal, Kind, Purpose, Status
from apps.correspondence.outgoing import (
    discard_start_draft,
    draft_cancellation_letter,
    draft_end_letter,
    draft_start_letter,
    end_sources,
    general_refusal_message,
)
from apps.engagements.models import Engagement, EngagementStatus
from apps.reports.models import PeriodicReport


class CancelOutcome(models.TextChoices):
    """ما فعله إلغاء المهمة بكتبها؛ والاسم رسالته للمستخدم."""

    NOTHING = "nothing", gettext_lazy("لا شيء يلزم في كتب هذه المهمة الآن.")
    DRAFT_DELETED = "draft_deleted", gettext_lazy("حُذفت مسودة كتاب البدء.")
    LETTER_DRAFTED = "letter_drafted", gettext_lazy("أُنشئت مسودة كتاب الإلغاء.")


@dataclass(frozen=True)
class LettersTab:
    rows: list  # ما يراه المستخدم من قيود المهمة
    can_create_start: bool
    can_create_end: bool
    can_create_cancellation: bool
    has_leftover_start: bool  # أُلغيت المهمة وفشل حذف كتاب بدئها غير المرقّم
    can_retry: bool
    dismissals: list  # بنود النقص المغلقة، لمن يرى السجل كله وحده


def create_start_draft(engagement_id, *, actor, ip) -> Entry | None:
    """مسودة البدء التلقائية بعد نجاح بدء المهمة، أو None إن وُجد كتابها أو لم يلزم. بلا فحص نطاق: `actor` بدأ المهمة الآن."""
    with transaction.atomic():
        engagement = Engagement.objects.select_for_update(of=("self",)).get(pk=engagement_id)
        if not letter_needed(actor, engagement, START):
            return None
        return draft_start_letter(engagement, actor=actor, ip=ip, by_system=True)


def log_letter_failure(logger, step, engagement, error):
    """الصنف والموضع بلا الرسالة: خطأ القاعدة قد يحمل صف الكتاب كله، ونصه لا يدخل سجل الخادم."""
    frames = "".join(traceback.format_tb(error.__traceback__))
    logger.error("%s failed for engagement %s: %s\n%s", step, engagement.pk, type(error).__name__, frames)


def create_end_draft(report_id, *, actor, ip) -> Entry | None:
    """مسودة الانتهاء التلقائية بعد نجاح إصدار تقرير نتائج، أو None إن وُجد كتابها أو لم يلزم أو حُجب عن `actor` أحد مصدريه.

    الكتاب عن أول تقرير نتائج صدر للمهمة لا عن `report_id`، فإصداران معاً أو متتاليان لهما كتاب واحد. بلا فحص نطاق: `actor` أصدره الآن.
    """
    with transaction.atomic():
        engagement_id = PeriodicReport.objects.values_list("engagement_id", flat=True).get(pk=report_id)
        engagement = Engagement.objects.select_for_update(of=("self",)).get(pk=engagement_id)
        return _create_end(engagement, actor=actor, ip=ip, by_system=True)


def _create_end(engagement, *, actor, ip, by_system) -> Entry | None:
    """المهمة مقفلة. ومصدرا الكتاب يُقفلان قبل الشرط، فلا يتغير تصنيفهما ولا رؤيتهما بعده."""
    report = first_results_report(engagement)
    sources = locked_starts_first(end_sources(engagement, report))
    if not letter_needed(actor, engagement, END):
        return None
    return draft_end_letter(engagement, report, sources, actor=actor, ip=ip, by_system=by_system)


def engagement_cancelled(engagement_id, *, actor, ip) -> CancelOutcome:
    """يعالج كتاب بدء مهمة أُلغيت: غير المرقّم يُحذف، والمرقّم القائم تُفتح له مسودة كتاب إلغاء. وتكراره آمن.

    بعد تثبيت الإلغاء وبمعاملة مستقلة، ومن زر «أعد المحاولة». بلا فحص صلاحية ولا نطاق: `actor` ألغى المهمة، أو فحصه العرض.
    """
    with transaction.atomic():
        engagement = Engagement.objects.select_for_update(of=("self",)).get(pk=engagement_id)
        if engagement.status != EngagementStatus.CANCELLED:
            return CancelOutcome.NOTHING
        start = _locked_start_letter(engagement)
        if start is not None and start.status in UNNUMBERED_STATUSES:
            discard_start_draft(start, actor=actor, ip=ip)
            return CancelOutcome.DRAFT_DELETED
        if not letter_needed(actor, engagement, CANCELLATION):
            return CancelOutcome.NOTHING
        draft_cancellation_letter(engagement, start, actor=actor, ip=ip, by_system=True)
        return CancelOutcome.LETTER_DRAFTED


def request_letter(engagement_id, kind, *, actor, ip) -> Entry:
    """ينشئ الكتاب الناقص بطلب المستخدم: كتاب البدء، أو كتاب الانتهاء أو الإلغاء إن فشل إنشاؤه أو حُذفت مسودته."""
    if not actor.has_permission("correspondence.prepare"):
        raise PermissionDenied
    if kind not in (START, END, CANCELLATION):
        raise Http404
    with transaction.atomic():
        engagement = get_object_or_404(linkable_engagements(actor).select_for_update(of=("self",)), pk=engagement_id)
        if kind == END:
            if letter := _create_end(engagement, actor=actor, ip=ip, by_system=False):
                return letter
            raise ValidationError(general_refusal_message())
        start = _locked_start_letter(engagement) if kind == CANCELLATION else None  # قبل الشرط، فلا يتغير بعده
        if not letter_needed(actor, engagement, kind):
            raise ValidationError(general_refusal_message())
        if kind == CANCELLATION:
            return draft_cancellation_letter(engagement, start, actor=actor, ip=ip, by_system=False)
        return draft_start_letter(engagement, actor=actor, ip=ip, by_system=False)


def engagement_letters(user, engagement) -> LettersTab | None:
    """تبويب «المراسلات» كما يراه المستخدم، أو None لمن لا يرى سجل البريد."""
    if not user.has_permission("correspondence.view"):
        return None
    rows = visible_entries(user).filter(engagement=engagement).with_awaiting().select_related("party_entity", "current_referral", "engagement")
    rows = list(rows.order_by("-created_at", "-pk"))
    may_request = may_request_letters(user, engagement)
    has_leftover_start = engagement.status == EngagementStatus.CANCELLED and any(
        row.kind == Kind.START and row.status in UNNUMBERED_STATUSES for row in rows
    )
    return LettersTab(
        rows=rows,
        can_create_start=may_request and letter_needed(user, engagement, START),
        can_create_end=may_request and letter_needed(user, engagement, END),
        can_create_cancellation=may_request and letter_needed(user, engagement, CANCELLATION),
        has_leftover_start=has_leftover_start,
        can_retry=has_leftover_start and user.has_permission("correspondence.approve"),
        dismissals=_dismissals(user, engagement),
    )


def may_request_letters(user, engagement) -> bool:
    """هل يملك المستخدم أزرار إنشاء كتب هذه المهمة متى لزمت؟"""
    return user.has_permission("correspondence.prepare") and linkable_engagements(user).filter(pk=engagement.pk).exists()


def _dismissals(user, engagement) -> list:
    """بند الإلغاء المغلق يدل على كتاب بدء قد يكون محجوباً، فلا يراه من لا يرى السجل كله. وما استثناه الترحيل لم يغلقه أحد."""
    if register_scope(user) != "all":
        return []
    return list(GapDismissal.objects.filter(engagement=engagement, by__isnull=False).select_related("by").order_by("at"))


def cancellation_to_complete(user, engagement) -> Entry | None:
    """كتاب إلغاء المهمة ما دام غير معتمد وكتاب بدئها قائماً، لمن يرى الكتابين معاً؛ وإلا None."""
    if engagement.status != EngagementStatus.CANCELLED:
        return None
    visible = visible_entries(user)
    return visible.filter(
        engagement=engagement,
        purpose=Purpose.CANCELLATION,
        status__in=UNNUMBERED_STATUSES,
        refers_to__in=visible.filter(status__in=SIGNABLE_STATUSES),
    ).first()


def missing_end_letter(user, engagement):
    """نقص كتاب انتهاء مهمة مكتملة، ومعه مسودته إن وُجدت، لمن المهمة في نطاقه من سجل البريد؛ وإلا None. شرطه شرط قائمة النواقص."""
    if engagement.status != EngagementStatus.COMPLETED or not user.has_permission("correspondence.view"):
        return None
    return needed_letter(user, linkable_engagements(user).filter(pk=engagement.pk), END)


def _locked_start_letter(engagement) -> Entry | None:
    """كتاب بدء المهمة القائم مقفلاً، رآه المستخدم أم لم يره. يُستدعى بعد قفل المهمة."""
    letters = Entry.objects.select_for_update(of=("self",)).filter(engagement=engagement, kind=Kind.START, is_deleted=False)
    return letters.exclude(status=Status.CANCELLED).first()
