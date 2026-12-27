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
from apps.correspondence.commissions import Cleared, clear_reference, deferring, locked_starts_first, record_returned
from apps.correspondence.common import (
    changed_links_message,
    clean_reason,
    is_preparer,
    locked_engagement,
    locked_entry,
    locked_letters,
    record,
    refuse_archived,
)
from apps.correspondence.models import Circulation, Classification, Direction, Entry, Kind, Status
from apps.engagements.models import Engagement


def reclassify(entry_id, classification, circulation_scope, *, actor, ip) -> Entry:
    """الرفع لمن سجّل القيد أو أعدّه وللمدير ومعاونه، في أي حالة ولو أُغلق أو أُلغي أو أُرشف؛ والخفض للمدير ومعاونه، ولا يكون لمؤرشف.

    كتاب الإلغاء يحمل عدد كتاب البدء ومخاطَبه، فلا يقل عنه: رفع كتاب البدء يرفعه معه، وخفضه دونه مرفوض.
    وكتاب الانتهاء كذلك مع مصدريه: كتاب البدء وقيد التقرير.
    والرد كذلك مع وارد «سري للغاية». وما طُبع فيه مرجع التكليف من وارد كهذا لا ينزل تصنيفه، ويتغير تداوله.
    والوارد المكلِّف يصير «سري للغاية» فيزول مرجعه من مهمته ومسوداتها، ويرتفع معه ما طُبع فيه (§8.3)؛
    و`raised_letters` على القيد المعاد أعداد ما كان الفاعل يراه من هذه.
    وتُقفل المهمة ثم الوارد ثم مصادر الكتاب (كتاب البدء أولاً) قبل ما يتبعها.
    """
    if classification not in Classification.values or circulation_scope not in Circulation.values:
        raise ValidationError(_("التصنيف أو نطاق التداول غير صحيح."))
    level = classification, circulation_scope
    with transaction.atomic():
        found = get_object_or_404(visible_entries(actor), pk=entry_id)
        engagement = _locked_engagements(found.engagement_id).get(found.engagement_id) if found.is_commission else None
        # ما يرد عليه الكتاب وما طُبع مرجعه فيه قد يكونان واردين، فيُقفلان بترتيب إنشائهما
        incomings = {row.pk: row for row in locked_letters(pk__in={found.reply_to_id, found.commission_source_id} - {None})}
        received, source = incomings.get(found.reply_to_id), incomings.get(found.commission_source_id)
        lock = locked_starts_first if found.kind == Kind.END else locked_letters  # ولغيره مصدر واحد
        sources = lock(level_sources(found))
        entry = locked_entry(actor, entry_id)
        if _links(entry) != _links(found):
            raise ValidationError(changed_links_message())
        lowers = _is_lower(entry, classification, circulation_scope)
        if not may_reclassify(actor, entry) or (lowers and not actor.has_permission("correspondence.approve")):
            raise PermissionDenied
        if lowers:
            refuse_archived(entry)
            if any(_is_lower(source, *level) for source in sources):
                if entry.kind == Kind.END:
                    raise ValidationError(_("لا يقل تصنيف كتاب الانتهاء ولا نطاق تداوله عن كتاب البدء ولا عن قيد التقرير."))
                raise ValidationError(_("لا يقل تصنيف كتاب الإلغاء ولا نطاق تداوله عن كتاب البدء الذي يشير إليه."))
            if received and reply_level(received, entry, classification) != level[0]:
                raise ValidationError(_("لا يقل تصنيف الرد عن الوارد الذي يرد عليه ما دام الوارد «سري للغاية»."))
            # التداول وحده يتغيّر: كتاب كُتب مرجعه باليد يبقى «سري» تحت وارد «سري للغاية»
            declassifies = _is_lower(entry, classification, entry.circulation_scope)
            if source and declassifies and reply_level(source, entry, classification) != level[0]:
                # لا يُذكر الوارد: قد لا يراه الفاعل
                raise ValidationError(_("طُبع في هذا الكتاب مرجع تكليف مقيَّد، فلا يُخفض تصنيفه الآن."))
        entry.raised_letters = []
        if _level(entry) != level:
            hides = level[0] == Classification.TOP_SECRET != entry.classification
            followers = _locked_followers(entry, level, engagement if hides else None)
            followers = [change for change in followers if _level(change[0]) != change[1]]
            printed = [row for row, _new, _detail in followers if row.commission_source_id == entry.pk]
            # قبل الرفع: بعده قد لا يرى الفاعل كتاباً كان يراه
            entry.raised_letters = _visible_references(actor, printed)
            cleared = clear_reference(engagement, entry) if engagement and hides else Cleared()
            returned = {letter.pk: letter for letter in cleared.returned}  # ما عاد إلى مسودة وارتفع معاً صف واحد
            followers = [(returned.get(row.pk, row), new, detail) for row, new, detail in followers]
            detail = {**cleared.detail, "affected_letters": len(printed)} if engagement or printed else {}
            change_levels([(entry, level, detail), *followers], actor, ip)
            record_returned(cleared, entry, actor=actor, ip=ip)
    return entry


def _links(entry):
    """ما قُرئ من القيد بلا قفل لمعرفة ما يُقفل قبله."""
    return entry.reply_to_id, entry.commission_source_id, entry.refers_to_id, _commissioned(entry)


def _commissioned(entry):
    """المهمة التي كلّف بها الوارد، أو None."""
    return entry.engagement_id if entry.is_commission else None


def _locked_engagements(*ids) -> dict:
    """المهام مقفلة بترتيب معرّفاتها، ولو كانت خارج نطاق الفاعل أو محذوفة منطقياً."""
    rows = Engagement.objects.select_for_update(of=("self",)).filter(pk__in=[pk for pk in ids if pk]).order_by("pk")
    return {row.pk: row for row in rows}


def _visible_references(actor, letters) -> list:
    seen = set(visible_entries(actor).filter(pk__in=[row.pk for row in letters]).values_list("pk", flat=True))
    return [row.reference for row in letters if row.pk in seen]


def reply_level(received, letter, classification=None):
    """تصنيف الرد على هذا الوارد، أو ما طُبع فيه مرجعه: لا يقل عنه إن كان «سري للغاية» (قرار خطة متابعة الوارد 5)، وإلا فتصنيفه."""
    if received.classification == Classification.TOP_SECRET:
        return Classification.TOP_SECRET
    return classification or letter.classification


def level_sources(letter):
    """شرط ما لا يقل الكتاب عنه تصنيفاً ولا تداولاً: ما يشير إليه، وقيد التقرير الذي عنه كتاب الانتهاء. وفارغ لغيرهما."""
    return Q(pk__in={letter.refers_to_id} - {None}) | Q(kind=Kind.REPORT, report__in={letter.about_report_id} - {None})


def strictest(rows) -> tuple:
    """(التصنيف، التداول) الأشد من مستويات هذه الصفوف، كل منهما على حدة."""
    first, *others = rows
    level = _level(first)
    for row in others:
        level = _at_least(row, *level)
    return level


def _locked_followers(entry, level, engagement=None):
    """ما يرتفع مع القيد من كتب، مقفلاً: كتابا الإلغاء والانتهاء مع كتاب البدء، وكتاب الانتهاء مع قيد تقريره، والردود مع وارد
    صار «سري للغاية» ومعها ما يشير إليها من هذه.

    ومعها ما طُبع فيه مرجع التكليف منه. ومنها ما أُلغي أو صدر: رقمه ومحتواه باقيان في السجل. وتُقفل كلها بترتيب واحد:
    كتب البدء ثم غيرها. و`engagement` المهمة التي سيزول مرجعها، فتُقفل كتبها معها وإن لم ترتفع.
    """
    if entry.kind in (Kind.START, Kind.REPORT):
        follows = Q(refers_to=entry) if entry.kind == Kind.START else Q(kind=Kind.END, about_report=entry.report_id)
        detail = {"follows_start_letter" if entry.kind == Kind.START else "follows_report": True}
        return [(row, _at_least(row, *level), detail) for row in locked_letters(follows)]
    if entry.direction != Direction.INCOMING or level[0] != Classification.TOP_SECRET:
        return []
    carries = Q(reply_to=entry) | Q(commission_source=entry)
    of_starts = Q(refers_to__kind=Kind.START) & (Q(refers_to__reply_to=entry) | Q(refers_to__commission_source=entry))
    rows = locked_starts_first(carries | of_starts | deferring(engagement) if engagement else carries | of_starts)
    by_id = {row.pk: row for row in rows}
    followers = []
    for row in rows:
        origin = by_id.get(row.refers_to_id)
        causes = {
            "follows_incoming": any(letter.reply_to_id == entry.pk for letter in (row, origin) if letter),
            "follows_commission": any(letter.commission_source_id == entry.pk for letter in (row, origin) if letter),
        }
        causes = {name: True for name, applies in causes.items() if applies}
        if causes:
            followers.append((row, (level[0], row.circulation_scope), {**causes, "related_entry_id": str(entry.pk)}))
    return followers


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
    """يربط القيد بمهمة في نطاق المستخدم، أو يفك الربط بـNone. وما بعد الربط الأول المفتوح (`may_link`) للمدير ومعاونه.

    ونقل الوارد المكلِّف أو فكه يزيل مرجعه من مهمته كما يزيله رفع تصنيفه (§8.3)، ولا يعود به تكليفاً لغيرها؛
    و`reference_removed` على القيد المعاد: هل أُزيل الآن؟
    """
    # 404 قبل أي رسالة عن المهمة؛ يُعاد بعد القفل
    found = get_object_or_404(visible_entries(actor), pk=entry_id)
    if found.kind == Kind.REPORT:
        raise ValidationError(_("مهمة قيد التقرير تتبع التقرير نفسه، فلا تتغير هنا."))
    if found.has_fixed_engagement:
        raise ValidationError(_("مهمة كتاب البدء أو الانتهاء أو الإلغاء لا تتغير بعد إنشائه."))
    with transaction.atomic():
        if found.is_commission:  # مهمتان: تُقفلان بترتيب واحد أياً كان اتجاه النقل
            old = _locked_engagements(found.engagement_id, engagement_id)[found.engagement_id]
        engagement = locked_engagement(actor, engagement_id)
        entry = locked_entry(actor, entry_id)
        if _commissioned(entry) != _commissioned(found):
            raise ValidationError(changed_links_message())
        refuse_archived(entry)
        if not may_link(actor, entry):
            raise PermissionDenied
        old_id, entry.reference_removed = entry.engagement_id, False
        if engagement != entry.engagement:
            cleared, detail = Cleared(), {}
            if entry.is_commission:
                cleared = clear_reference(old, entry)
                entry.is_commission, entry.reference_removed, detail = False, cleared.replaced, cleared.detail
            entry.engagement = engagement
            entry.save()
            record(
                "entry_linked",
                entry,
                actor,
                ip,
                old_engagement=str(old_id) if old_id else None,
                new_engagement=str(engagement.pk) if engagement else None,
                **detail,
            )
            record_returned(cleared, entry, actor=actor, ip=ip)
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
