"""كتب المهمة: مسودة البدء، وزر إنشائها، وتبويب «المراسلات» (docs/specs/correspondence.md §6.1 و§6.4).

وجود الكتاب يُحسب من الواقع لا مما يراه المستخدم، والرفض رسالة عامة واحدة، فلا يُستدل بها على كتاب محجوب.
"""
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from apps.correspondence.access import linkable_engagements, visible_entries
from apps.correspondence.models import SIGNABLE_STATUSES, Entry, Kind, Purpose, Status
from apps.correspondence.outgoing import draft_start_letter
from apps.engagements.models import Engagement, EngagementStatus

START, CANCELLATION = Kind.START.value, Purpose.CANCELLATION.value


@dataclass(frozen=True)
class LettersTab:
    rows: list  # ما يراه المستخدم من قيود المهمة
    can_create_start: bool


def create_start_draft(engagement_id, *, actor, ip) -> Entry | None:
    """مسودة البدء التلقائية بعد نجاح بدء المهمة، أو None إن وُجد كتابها أو لم يلزم. بلا فحص نطاق: `actor` بدأ المهمة الآن."""
    with transaction.atomic():
        engagement = Engagement.objects.select_for_update(of=("self",)).get(pk=engagement_id)
        if not letter_needed(actor, engagement, START):
            return None
        return draft_start_letter(engagement, actor=actor, ip=ip, by_system=True)


def request_letter(engagement_id, kind, *, actor, ip) -> Entry:
    """ينشئ الكتاب الناقص بطلب المستخدم. كتاب الإلغاء شرطه هنا، ولا نص له بعد، فطلبه مرفوض دائماً."""
    if not actor.has_permission("correspondence.prepare"):
        raise PermissionDenied
    if kind not in (START, CANCELLATION):
        raise Http404
    with transaction.atomic():
        engagement = get_object_or_404(linkable_engagements(actor).select_for_update(of=("self",)), pk=engagement_id)
        if kind != START or not letter_needed(actor, engagement, kind):
            raise ValidationError(_("لا يلزم إنشاء كتاب لهذه المهمة الآن."))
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
    return LettersTab(
        rows=list(rows.order_by("-created_at", "-pk")),
        can_create_start=user.has_permission("correspondence.prepare")
        and linkable_engagements(user).filter(pk=engagement.pk).exists()
        and letter_needed(user, engagement, START),
    )
