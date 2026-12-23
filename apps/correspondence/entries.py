"""إجراءات القيد المشتركة بين الوارد والصادر: التصنيف والربط بمهمة (docs/specs/correspondence.md §10).

ليس أي منهما من محتوى الكتاب (§5.1)، فلا يعيده إلى مسودة ولا يمسح مراجعته.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from apps.correspondence.access import visible_entries
from apps.correspondence.common import is_preparer, locked_engagement, locked_entry, record
from apps.correspondence.models import Circulation, Classification, Direction, Entry, Kind


def reclassify(entry_id, classification, circulation_scope, *, actor, ip) -> Entry:
    """الرفع لمن سجّل القيد أو أعدّه وللمدير ومعاونه، في أي حالة ولو أُغلق أو أُلغي؛ والخفض للمدير ومعاونه."""
    if classification not in Classification.values or circulation_scope not in Circulation.values:
        raise ValidationError(_("التصنيف أو نطاق التداول غير صحيح."))
    with transaction.atomic():
        entry = locked_entry(actor, entry_id)
        old = entry.classification, entry.circulation_scope
        if not may_reclassify(actor, entry) or (
            not actor.has_permission("correspondence.approve") and _is_lower(entry, classification, circulation_scope)
        ):
            raise PermissionDenied
        if old != (classification, circulation_scope):
            entry.classification, entry.circulation_scope = classification, circulation_scope
            entry.save()
            record(
                "entry_reclassified",
                entry,
                actor,
                ip,
                old_classification=old[0],
                new_classification=classification,
                old_circulation_scope=old[1],
                new_circulation_scope=circulation_scope,
            )
    return entry


def link_engagement(entry_id, engagement_id, *, actor, ip) -> Entry:
    """يربط القيد بمهمة في نطاق المستخدم، أو يفك الربط بـNone. وما بعد الربط الأول المفتوح (`may_link`) للمدير ومعاونه."""
    # 404 قبل أي رسالة عن المهمة؛ يُعاد بعد القفل
    if get_object_or_404(visible_entries(actor), pk=entry_id).kind == Kind.REPORT:
        raise ValidationError(_("مهمة قيد التقرير تتبع التقرير نفسه، فلا تتغير هنا."))
    with transaction.atomic():
        engagement = locked_engagement(actor, engagement_id)
        entry = locked_entry(actor, entry_id)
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


def may_reclassify(user, entry) -> bool:
    """من يغيّر التصنيف في أي حالة؛ والخفض يزيد عليه شرط `reclassify`."""
    return user.has_permission("correspondence.approve") or is_preparer(user, entry)


def may_link(user, entry) -> bool:
    """أول ربط لوارد لم يُغلق أو لصادر لم يُعتمد: لمن يملك الإحالة، ولمُعدّ الصادر؛ وما عداه للمدير ومعاونه."""
    if entry.kind == Kind.REPORT:  # مهمته تتبع التقرير
        return False
    outgoing = entry.direction == Direction.OUTGOING
    is_open = entry.number is None if outgoing else not entry.was_closed
    if entry.engagement_id is not None or not is_open:
        return user.has_permission("correspondence.approve")
    if user.has_permission("correspondence.refer"):
        return True
    return outgoing and user.has_permission("correspondence.prepare") and is_preparer(user, entry)


def _is_lower(entry, classification, circulation_scope):
    levels, scopes = Classification.values, Circulation.values  # مرتبة من الأوسع إلى الأشد
    return levels.index(classification) < levels.index(entry.classification) or scopes.index(
        circulation_scope
    ) < scopes.index(entry.circulation_scope)
