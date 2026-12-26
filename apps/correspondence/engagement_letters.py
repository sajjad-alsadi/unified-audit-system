"""كتب المهمة: مسودة البدء، ومعالجتها عند إلغاء المهمة، وأزرارها، وتبويب «المراسلات» (docs/specs/correspondence.md §6.1 و§6.3 و§6.4).

وجود الكتاب يُحسب من الواقع لا مما يراه المستخدم، والرفض رسالة عامة واحدة، فلا يُستدل بها على كتاب محجوب.
ترتيب القفل: المهمة، ثم كتاب البدء، ثم كتاب الإلغاء، ثم العدّاد، ثم أول `record`.
"""
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.correspondence.access import linkable_engagements, visible_entries
from apps.correspondence.models import SIGNABLE_STATUSES, UNNUMBERED_STATUSES, Entry, Kind, Purpose, Status
from apps.correspondence.outgoing import discard_start_draft, draft_cancellation_letter, draft_start_letter
from apps.engagements.models import Engagement, EngagementStatus

START, CANCELLATION = Kind.START.value, Purpose.CANCELLATION.value


class CancelOutcome(models.TextChoices):
    """ما فعله إلغاء المهمة بكتبها؛ والاسم رسالته للمستخدم."""

    NOTHING = "nothing", gettext_lazy("لا شيء يلزم في كتب هذه المهمة الآن.")
    DRAFT_DELETED = "draft_deleted", gettext_lazy("حُذفت مسودة كتاب البدء.")
    LETTER_DRAFTED = "letter_drafted", gettext_lazy("أُنشئت مسودة كتاب الإلغاء.")


@dataclass(frozen=True)
class LettersTab:
    rows: list  # ما يراه المستخدم من قيود المهمة
    can_create_start: bool
    can_create_cancellation: bool
    has_leftover_start: bool  # أُلغيت المهمة وفشل حذف كتاب بدئها غير المرقّم
    can_retry: bool


def create_start_draft(engagement_id, *, actor, ip) -> Entry | None:
    """مسودة البدء التلقائية بعد نجاح بدء المهمة، أو None إن وُجد كتابها أو لم يلزم. بلا فحص نطاق: `actor` بدأ المهمة الآن."""
    with transaction.atomic():
        engagement = Engagement.objects.select_for_update(of=("self",)).get(pk=engagement_id)
        if not letter_needed(actor, engagement, START):
            return None
        return draft_start_letter(engagement, actor=actor, ip=ip, by_system=True)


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
    """ينشئ الكتاب الناقص بطلب المستخدم: كتاب البدء، أو كتاب الإلغاء إن فشل إنشاؤه أو حُذفت مسودته."""
    if not actor.has_permission("correspondence.prepare"):
        raise PermissionDenied
    if kind not in (START, CANCELLATION):
        raise Http404
    with transaction.atomic():
        engagement = get_object_or_404(linkable_engagements(actor).select_for_update(of=("self",)), pk=engagement_id)
        start = _locked_start_letter(engagement) if kind == CANCELLATION else None  # قبل الشرط، فلا يتغير بعده
        if not letter_needed(actor, engagement, kind):
            raise ValidationError(_("لا يلزم إنشاء كتاب لهذه المهمة الآن."))
        if kind == CANCELLATION:
            return draft_cancellation_letter(engagement, start, actor=actor, ip=ip, by_system=False)
        return draft_start_letter(engagement, actor=actor, ip=ip, by_system=False)


def letter_needed(user, engagement, kind) -> bool:
    """هل ينقص المهمةَ هذا الكتابُ الآن؟ شرط الإنشاء والزر معاً؛ ويُعاد فحصه بعد قفل المهمة.

    كتاب الإلغاء يحمل عدد كتاب البدء ومخاطَبه، فلا يلزم من لا يرى كتاب البدء نفسه.
    """
    if engagement.is_deleted:
        return False
    cancelled = engagement.status == EngagementStatus.CANCELLED
    letters = Entry.objects.filter(engagement=engagement, is_deleted=False).exclude(status=Status.CANCELLED)
    if kind == START:
        return engagement.started_at is not None and not cancelled and not letters.filter(kind=Kind.START).exists()
    numbered = visible_entries(user).filter(engagement=engagement, kind=Kind.START, status__in=SIGNABLE_STATUSES)
    return cancelled and numbered.exists() and not letters.filter(purpose=Purpose.CANCELLATION).exists()


def engagement_letters(user, engagement) -> LettersTab | None:
    """تبويب «المراسلات» كما يراه المستخدم، أو None لمن لا يرى سجل البريد."""
    if not user.has_permission("correspondence.view"):
        return None
    rows = visible_entries(user).filter(engagement=engagement).with_awaiting().select_related("party_entity")
    rows = list(rows.order_by("-created_at", "-pk"))
    may_request = user.has_permission("correspondence.prepare") and linkable_engagements(user).filter(pk=engagement.pk).exists()
    has_leftover_start = engagement.status == EngagementStatus.CANCELLED and any(
        row.kind == Kind.START and row.status in UNNUMBERED_STATUSES for row in rows
    )
    return LettersTab(
        rows=rows,
        can_create_start=may_request and letter_needed(user, engagement, START),
        can_create_cancellation=may_request and letter_needed(user, engagement, CANCELLATION),
        has_leftover_start=has_leftover_start,
        can_retry=has_leftover_start and user.has_permission("correspondence.approve"),
    )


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


def _locked_start_letter(engagement) -> Entry | None:
    """كتاب بدء المهمة القائم مقفلاً، رآه المستخدم أم لم يره. يُستدعى بعد قفل المهمة."""
    letters = Entry.objects.select_for_update(of=("self",)).filter(engagement=engagement, kind=Kind.START, is_deleted=False)
    return letters.exclude(status=Status.CANCELLED).first()
