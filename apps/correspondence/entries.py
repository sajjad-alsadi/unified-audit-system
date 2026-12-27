"""إجراءات القيد المشتركة بين الوارد والصادر: التصنيف والربط بمهمة وإعادة الفتح والأرشفة (docs/specs/correspondence.md §4.1 و§10).

ليس أي منها من محتوى الكتاب (§5.1)، فلا يعيده إلى مسودة ولا يمسح مراجعته.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.correspondence.access import visible_entries
from apps.correspondence.common import (
    changed_links_message,
    clean_reason,
    is_preparer,
    locked_engagement,
    locked_entry,
    record,
    refuse_archived,
)
from apps.correspondence.models import Circulation, Classification, Direction, Entry, Kind, Purpose, Status


def reclassify(entry_id, classification, circulation_scope, *, actor, ip) -> Entry:
    """الرفع لمن سجّل القيد أو أعدّه وللمدير ومعاونه، في أي حالة ولو أُغلق أو أُلغي أو أُرشف؛ والخفض للمدير ومعاونه، ولا يكون لمؤرشف.

    كتاب الإلغاء يحمل عدد كتاب البدء ومخاطَبه، فلا يقل عنه: رفع كتاب البدء يرفعه معه، وخفضه دونه مرفوض.
    والرد كذلك مع وارد «سري للغاية»، في تصنيفه وحده. ويُقفل الوارد ثم كتاب البدء قبل ما يتبعهما.
    """
    if classification not in Classification.values or circulation_scope not in Circulation.values:
        raise ValidationError(_("التصنيف أو نطاق التداول غير صحيح."))
    level = classification, circulation_scope
    with transaction.atomic():
        found = get_object_or_404(visible_entries(actor), pk=entry_id)
        received = found.reply_to_id and _locked(pk=found.reply_to_id)[0]
        start = found.purpose == Purpose.CANCELLATION and _locked(pk=found.refers_to_id)[0]
        entry = locked_entry(actor, entry_id)
        if entry.reply_to_id != found.reply_to_id:
            raise ValidationError(changed_links_message())
        lowers = _is_lower(entry, classification, circulation_scope)
        if not may_reclassify(actor, entry) or (lowers and not actor.has_permission("correspondence.approve")):
            raise PermissionDenied
        if lowers:
            refuse_archived(entry)
            if start and _is_lower(start, *level):
                raise ValidationError(_("لا يقل تصنيف كتاب الإلغاء ولا نطاق تداوله عن كتاب البدء الذي يشير إليه."))
            if received and reply_level(received, entry, classification) != level[0]:
                raise ValidationError(_("لا يقل تصنيف الرد عن الوارد الذي يرد عليه ما دام الوارد «سري للغاية»."))
        if _level(entry) != level:
            changes = [(entry, level, {}), *_locked_followers(entry, level)]
            change_levels([change for change in changes if _level(change[0]) != change[1]], actor, ip)
    return entry


def reply_level(received, letter, classification=None):
    """تصنيف الرد على هذا الوارد: لا يقل عنه إن كان «سري للغاية» (قرار خطة متابعة الوارد 5)، وإلا فتصنيفه."""
    if received.classification == Classification.TOP_SECRET:
        return Classification.TOP_SECRET
    return classification or letter.classification


def _locked_followers(entry, level):
    """ما يرتفع مع القيد من كتب، مقفلاً: كتب الإلغاء مع كتاب البدء، والردود مع وارد صار «سري للغاية» ومعها كتب إلغائها.

    ومنها ما أُلغي أو صدر: رقمه ومحتواه باقيان في السجل. وكتب البدء تُقفل قبل غيرها.
    """
    cancellations = Q(purpose=Purpose.CANCELLATION, refers_to__kind=Kind.START)
    if entry.kind == Kind.START:
        return [(row, _at_least(row, *level), {"follows_start_letter": True}) for row in _locked(cancellations, refers_to=entry)]
    if entry.direction != Direction.INCOMING or level[0] != Classification.TOP_SECRET:
        return []
    starts = _locked(reply_to=entry, kind=Kind.START)
    others = _locked(Q(reply_to=entry) & ~Q(kind=Kind.START) | cancellations & Q(refers_to__in=starts))
    related = {"follows_incoming": True, "related_entry_id": str(entry.pk)}
    return [(row, (level[0], row.circulation_scope), related) for row in (*starts, *others)]


def _locked(*conditions, **filters):
    """قيود غير محذوفة مقفلة بترتيب إنشائها."""
    rows = Entry.objects.select_for_update(of=("self",)).filter(*conditions, is_deleted=False, **filters)
    return list(rows.order_by("created_at", "pk"))


def change_levels(changes, actor, ip):
    """(القيد المقفل، مستواه الجديد، ما يزاد على حدثه). تُحفظ كلها قبل أول حدث."""
    old = [_level(entry) for entry, _new, _detail in changes]
    with transaction.atomic():
        for entry, new, _detail in changes:
            entry.classification, entry.circulation_scope = new
            entry.save()
        for (entry, new, detail), before in zip(changes, old, strict=True):
            record(
                "entry_reclassified",
                entry,
                actor,
                ip,
                old_classification=before[0],
                new_classification=new[0],
                old_circulation_scope=before[1],
                new_circulation_scope=new[1],
                **detail,
            )


def link_engagement(entry_id, engagement_id, *, actor, ip) -> Entry:
    """يربط القيد بمهمة في نطاق المستخدم، أو يفك الربط بـNone. وما بعد الربط الأول المفتوح (`may_link`) للمدير ومعاونه."""
    # 404 قبل أي رسالة عن المهمة؛ يُعاد بعد القفل
    found = get_object_or_404(visible_entries(actor), pk=entry_id)
    if found.kind == Kind.REPORT:
        raise ValidationError(_("مهمة قيد التقرير تتبع التقرير نفسه، فلا تتغير هنا."))
    if found.has_fixed_engagement:
        raise ValidationError(_("مهمة كتاب البدء أو الإلغاء لا تتغير بعد إنشائه."))
    with transaction.atomic():
        engagement = locked_engagement(actor, engagement_id)
        entry = locked_entry(actor, entry_id)
        refuse_archived(entry)
        if not may_link(actor, entry):
            raise PermissionDenied
        old_id = entry.engagement_id
        if engagement != entry.engagement:
            entry.engagement = engagement
            entry.save()
            record(
                "entry_linked",
                entry,
                actor,
                ip,
                old_engagement=str(old_id) if old_id else None,
                new_engagement=str(engagement.pk) if engagement else None,
            )
    return entry


def reopen(entry_id, reason, *, actor, ip) -> Entry:
    """يعيد فتح وارد مغلق أو قيد مؤرشف برقمه نفسه: الوارد يعود محالاً إن أُحيل قبل إغلاقه وإلا مسجّلاً، والصادر تبقى حالته ولو كان ملغى."""
    reason = clean_reason(reason, _("سبب إعادة الفتح إلزامي."))
    with transaction.atomic():
        entry = locked_entry(actor, entry_id)
        _require_approver(actor)
        if not may_reopen(actor, entry):
            raise ValidationError(_("هذا القيد غير مغلق ولا مؤرشف، فلا حاجة إلى إعادة فتحه."))
        if entry.direction == Direction.INCOMING:
            entry.status = Status.REFERRED if entry.current_referral_id else Status.REGISTERED
        entry.reopened_at, entry.reopen_reason = timezone.now(), reason
        entry.save()
        record("entry_reopened", entry, actor, ip, free_text={"reason": reason})
    return entry


def rearchive(entry_id, *, actor, ip) -> Entry:
    """يعيد إلى الأرشيف صادراً أُعيد فتحه. والوارد يعيده إغلاقه: مسح `reopened_at` وحده يعيد تعديله إلى مُسجِّله."""
    with transaction.atomic():
        entry = locked_entry(actor, entry_id)
        _require_approver(actor)
        if entry.direction == Direction.INCOMING:
            raise ValidationError(_("يعود الوارد إلى الأرشيف بإغلاقه."))
        if entry.reopened_at is None:
            raise ValidationError(_("لم يُعَد فتح هذا القيد من الأرشيف."))
        if not may_rearchive(actor, entry):
            raise ValidationError(_("ينتظر هذا القيد نسخته الموقّعة؛ يعود إلى الأرشيف برفعها."))
        entry.reopened_at = None
        entry.save()
        record("entry_rearchived", entry, actor, ip)
    return entry


def may_reopen(user, entry) -> bool:
    return user.has_permission("correspondence.approve") and (entry.status == Status.CLOSED or entry.is_archived)


def may_rearchive(user, entry) -> bool:
    return (
        user.has_permission("correspondence.approve")
        and entry.direction == Direction.OUTGOING
        and entry.reopened_at is not None
        and not awaiting_signed_copy(entry)
    )


def awaiting_signed_copy(entry) -> bool:
    return Entry.objects.awaiting_signed().filter(pk=entry.pk).exists()


def may_reclassify(user, entry) -> bool:
    """من يغيّر التصنيف في أي حالة؛ والخفض يزيد عليه شرط `reclassify`."""
    return user.has_permission("correspondence.approve") or is_preparer(user, entry)


def may_link(user, entry) -> bool:
    """أول ربط لوارد لم يُغلق أو لصادر لم يُعتمد: لمن يملك الإحالة، ولمُعدّ الصادر؛ وما عداه للمدير ومعاونه."""
    if entry.has_fixed_engagement or entry.is_archived:
        return False
    outgoing = entry.direction == Direction.OUTGOING
    is_open = entry.number is None if outgoing else not entry.was_closed
    if entry.engagement_id is not None or not is_open:
        return user.has_permission("correspondence.approve")
    if user.has_permission("correspondence.refer"):
        return True
    return outgoing and user.has_permission("correspondence.prepare") and is_preparer(user, entry)


def _require_approver(user):
    if not user.has_permission("correspondence.approve"):
        raise PermissionDenied


def _level(entry):
    return entry.classification, entry.circulation_scope


def _at_least(entry, classification, circulation_scope):
    """الأشد من مستوى القيد والمستوى المعطى، في كل من التصنيف والتداول."""
    # القيم مرتبة من الأوسع إلى الأشد
    return (
        max(entry.classification, classification, key=Classification.values.index),
        max(entry.circulation_scope, circulation_scope, key=Circulation.values.index),
    )


def _is_lower(entry, classification, circulation_scope):
    return _at_least(entry, classification, circulation_scope) != (classification, circulation_scope)
