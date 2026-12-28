"""نطاق القراءة الوحيد لسجل البريد (docs/specs/correspondence.md §10).

كل قائمة وصفحة ورابط وتنزيل وتنبيه وكشف يبدأ من `visible_entries`؛ والقيد خارجها يعيد 404.
لا يُبنى شرط رؤية في مكان آخر.
"""
import uuid

from django.db.models import Exists, OuterRef, Q

from apps.accounts.eligibility import DIVISION_STAFF_ROLES, register_scope
from apps.accounts.models import User
from apps.correspondence.models import (
    ISSUER_DIVISION,
    Classification,
    Direction,
    Entry,
    EntryFile,
    EntryParticipant,
    Status,
    assigned_to,
)
from apps.engagements.models import Engagement, EngagementMember

# قائمة سماح: تصنيف يُضاف لاحقاً يبقى مقيداً حتى يُدرج هنا
SCOPED_CLASSIFICATIONS = [Classification.PUBLIC, Classification.RESTRICTED, Classification.SECRET]


def _scope(user):
    return register_scope(user) if getattr(user, "is_authenticated", False) else None


def visible_entries(user):
    """القيود التي يراها المستخدم، كل قيد مرة واحدة وبلا المحذوف منطقياً.

    عضوية الشعبة (`DIVISION_STAFF_ROLES`) بحسب دور المُعدّ الآن: من رُقّي إلى دور المدير
    تخرج كتبه السابقة أيضاً من نطاق مسؤول شعبته السابقة.
    """
    scope = _scope(user)
    if scope is None:
        return Entry.objects.none()
    entries = Entry.objects.filter(is_deleted=False)
    if scope == "all":
        return entries
    shared = Q(engagement__in=_engagements(user, scope))
    # الشعبة الفارغة لا تطابق أحداً، وإلا اجتمع بها كل حساب بلا شعبة
    if scope == "division" and user.division:
        shared |= _prepared_by(User.objects.filter(division=user.division, role__code__in=DIVISION_STAFF_ROLES))
    return entries.filter(_personal(user, scope) | Q(classification__in=SCOPED_CLASSIFICATIONS) & shared)


def visible_files(user):
    """ملفات القيود المرئية؛ والمسحوب منها للمدير ومعاونه فقط (§9)."""
    rows = EntryFile.objects.filter(entry__in=visible_entries(user)).select_related("entry", "uploaded_by", "withdrawal__by")
    return rows if user.has_permission("correspondence.approve") else rows.filter(withdrawal__isnull=True)


def visible_ids(user, ids):
    """ما يراه المستخدم من هذه المعرّفات، باستعلام واحد؛ وما ليس معرّفاً لا يُرى."""
    known = {_as_uuid(value) for value in ids} - {None}
    return set(visible_entries(user).filter(pk__in=known).values_list("pk", flat=True)) if known else set()


def hidden_event_ids(user, events):
    """أحداث التدقيق التي تُحجب تفاصيلها عن المستخدم عند العرض: أحداث قيد أو ملفه لا يراه الآن (§10).

    وحدث أي كائن يذكر في `related_entry_id` قيداً آخر محجوب أيضاً ما لم يرَ القيدين معاً.
    في التفاصيل الموضوع القديم والجديد وأسماء الملفات والأسباب. ما حُذف قيده أو تعذّرت معرفته محجوب، إلا عمن يرى السجل كله.
    وإغلاق بند من النواقص محجوب عن كل من لا يرى السجل كله: بند الإلغاء يدل على كتاب بدء قد يكون محجوباً.
    وتوليد كشف السجل كذلك: من قارن عدد قيوده بكشف نفسه عرف كم حُجب عنه.
    استعلام واحد لكل دفعة أحداث.
    """
    if _scope(user) == "all":
        return set()
    whole_register = {event.pk for event in events if event.object_type == "GapDismissal" or event.event_code == "register_exported"}
    entry_ids = {event.pk: _entry_ids_of(event) for event in events}
    visible = visible_ids(user, set().union(*entry_ids.values()))
    return whole_register | {event_id for event_id, ids in entry_ids.items() if ids - visible}


def linkable_engagements(user):
    """المهام التي يجوز ربط قيد بها: مهام نطاق المستخدم نفسه، ولو كانت منتهية."""
    scope = _scope(user)
    return Engagement.objects.none() if scope is None else _engagements(user, scope)


def can_edit_record(user, entry):
    """تعديل بيانات الوارد: المُسجِّل حتى أول إحالة أو إغلاق، ثم المدير ومعاونه ولو أعيد فتحه (§8.1)؛ والمؤرشف لا يعدّله أحد."""
    if entry.direction != Direction.INCOMING or not visible_entries(user).filter(pk=entry.pk).exists():
        return False
    if entry.left_registrar:
        return user.has_permission("correspondence.approve") and not entry.is_archived
    return entry.created_by_id == user.pk


def is_current_assignee(user, entry):
    """هل القيد محال الآن إلى هذا المستخدم في شعبته التي أُحيل إليه فيها؟ لا يكفي أن يراه بصفة أخرى. ونظيره `Entry.objects.referred_to`."""
    referral = entry.current_referral
    return referral is not None and (referral.assignee_id, referral.division) == (user.pk, user.division)


def _entry_ids_of(event):
    """القيود التي يذكرها الحدث؛ وNone لمعرّف تعذّرت قراءته، فلا يُعدّ مرئياً."""
    found = set()
    if event.object_type in ("Entry", "EntryFile"):
        found.add(_as_uuid(event.object_id if event.object_type == "Entry" else event.detail.get("entry_id")))
    if "related_entry_id" in event.detail:
        found.add(_as_uuid(event.detail["related_entry_id"]))
    return found


def _as_uuid(value):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _engagements(user, scope):
    engagements = Engagement.objects.filter(is_deleted=False)
    if scope == "all":
        return engagements
    in_scope = Q(Exists(EngagementMember.objects.filter(engagement=OuterRef("pk"), user=user)))
    if scope == "division" and user.division:
        in_scope |= Q(division=user.division)
    return engagements.filter(in_scope)


def _personal(user, scope):
    """صفات تكفي وحدها ولو كان القيد «سري للغاية»: التسجيل والإعداد والمراجعة وطلبها والتوقيع والإحالة القائمة إليه."""
    # التوقيع لمن هو الآن مسؤول الشعبة المُصدِرة نفسها؛ من نُقل أو تغيّر دوره تسقط صفته ولو كان الكتاب مرقّماً
    headed = [issuer for issuer, division in ISSUER_DIVISION.items() if scope == "division" and division == user.division]
    return (
        Q(created_by=user)
        | Q(reviewed_by=user)
        | Q(review_requested_from=user)
        | Q(signatory=user, issuer__in=headed)
        | assigned_to(user)
        | Q(Exists(EntryParticipant.objects.filter(entry=OuterRef("pk"), user=user)))
    )


def _prepared_by(users):
    """ما أعدّه هؤلاء من الصادر؛ وتسجيل الوارد ليس إعداداً (§10 تفرّق بينهما)."""
    return Q(direction=Direction.OUTGOING) & (
        Q(created_by__in=users) | Q(Exists(EntryParticipant.objects.filter(entry=OuterRef("pk"), user__in=users)))
    )
