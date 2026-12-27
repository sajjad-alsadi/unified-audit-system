"""الوارد المكلِّف بمهمة غير مجدولة، ومرجع تكليفها الذي يظهر لكل من يرى المهمة وفي كتبها (docs/specs/correspondence.md §8.3).

الرابط `Entry.engagement` نفسه و`is_commission` عليه. ومسودات كتب المهمة تحمل المرجع حقلاً لا قيمة، فتغييره في المهمة
يصل إليها كلها؛ والمرقّم منها يُعرف بـ`commission_source`. ترتيب القفل: المهمة، ثم الوارد، ثم كتبها، ثم أول `record`.
"""
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext as _

from apps.correspondence import templating
from apps.correspondence.access import visible_entries
from apps.correspondence.common import locked_letters, record, reset_to_draft
from apps.correspondence.models import Classification, Direction, Entry, Kind, Status
from apps.correspondence.numbering import today
from apps.notifications.service import notify_correspondence_decided

# يُحفظان في المهمة والكتاب، فهما عربيان مهما كانت لغة الواجهة
NEUTRAL_REFERENCE = "تكليف محفوظ في سجل البريد"
RETURNED_REASON = "تغيّر مرجع التكليف في المهمة بعد تقديم الكتاب. راجع نصه وقدّمه من جديد."


@dataclass(frozen=True)
class Cleared:
    """ما فعله `clear_reference`."""

    replaced: bool = False
    drafts: int = 0  # غير المرقّم الذي يحمل المرجع، ومنه ما أُعيد
    returned: tuple = ()  # ما كان قيد الاعتماد فعاد إلى مسودة، محفوظاً ولم يُسجَّل حدثه

    @property
    def detail(self) -> dict:
        """ما يزاد على حدث الوارد: الوقوع والعدد، بلا النص القديم."""
        return {"reference_replaced": self.replaced, "affected_drafts": self.drafts}


def commission_choices(user):
    """الوارد الذي يصلح تكليفاً لمهمة ينشئها المستخدم: مرئي له، غير مؤرشف، وبلا مهمة."""
    received = visible_entries(user).filter(direction=Direction.INCOMING, engagement__isnull=True)
    return received.exclude(pk__in=Entry.objects.archived(today().year).values("pk"))


def commission_text(entry) -> str:
    """مرجع التكليف من الوارد: رقم كتابهم وتاريخه، أو رقمه في السجل. ولا شيء من «سري للغاية»."""
    if entry.classification == Classification.TOP_SECRET:
        return NEUTRAL_REFERENCE
    if not entry.their_number:
        return f"وارد {entry.reference}"
    return f"{entry.their_number} في {entry.their_date:%Y/%m/%d}" if entry.their_date else entry.their_number


def unknown_commission_message():
    return _("الوارد غير موجود أو مربوط بمهمة أو خارج نطاقك.")


def link_commission(engagement, entry_id, *, actor) -> Entry:
    """يقفل الوارد ويربطه تكليفاً للمهمة المحفوظة، ويعيده. داخل معاملة إنشائها وقبل أول حدث.

    المستدعي يشتق المرجع من الصف المعاد لا مما رآه قبله، ثم يستدعي `record_commission`.
    """
    try:
        entry = commission_choices(actor).select_for_update(of=("self",)).filter(pk=entry_id).first()
    except ValidationError:  # معرّف ليس UUID
        entry = None
    if entry is None:
        raise ValidationError({"commission": unknown_commission_message()})
    if not actor.has_permission("correspondence.approve"):
        raise PermissionDenied
    entry.engagement, entry.is_commission = engagement, True
    entry.save()
    return entry


def record_commission(entry, *, actor, ip) -> None:
    """حدث الربط، بعد حفظ كل صفوف المعاملة."""
    with transaction.atomic():
        record("entry_commission_linked", entry, actor, ip, engagement_id=str(entry.engagement_id))


def clear_reference(engagement, incoming) -> Cleared:
    """يضع العبارة المحايدة مكان مرجع المهمة، ويعيد كتبها قيد الاعتماد التي تحمله إلى مسودة وتُمسح مراجعتها.

    مشترك بين رفع التصنيف وفك الربط. المهمة و`incoming` مقفلان، ولا حدث كُتب بعد؛ ثم يسجّل المستدعي `detail` على
    حدث الوارد ويستدعي `record_returned`. والمسودات تتبع المهمة بلا تعديل. ومن رفع أو فك ليس مُعدّاً للكتب، فلا يُضاف مشاركاً.
    """
    if engagement.commission_ref == NEUTRAL_REFERENCE:
        return Cleared()
    engagement.commission_ref = NEUTRAL_REFERENCE
    engagement.save(update_fields=["commission_ref", "updated_at"])
    letters = [letter for letter in locked_starts_first(deferring(engagement)) if carries_reference(letter)]
    returned = tuple(letter for letter in letters if letter.status == Status.PENDING)
    for letter in returned:
        reset_to_draft(letter)
        letter.return_reason = RETURNED_REASON
        letter.save()
    return Cleared(True, len(letters), returned)


def holds_reference(entry) -> bool:
    """هل يزول مرجع من المهمة إن فُك هذا القيد عنها الآن؟"""
    return entry.is_commission and entry.engagement.commission_ref != NEUTRAL_REFERENCE


def record_returned(cleared, incoming, *, actor, ip) -> None:
    """أحداث الكتب المعادة وتنبيه مُعدّيها، بعد حفظ كل صفوف المعاملة."""
    with transaction.atomic():
        for letter in cleared.returned:
            event = record("outgoing_returned", letter, actor, ip, related_entry_id=str(incoming.pk))
            notify_correspondence_decided(letter, actor=actor, audit_event=event)


def deferring(engagement):
    """شرط كتب المهمة التي قد تحمل مرجعها حقلاً."""
    return Q(engagement=engagement, defers_commission_ref=True)


def locked_starts_first(condition) -> list:
    """كتب البدء ثم غيرها، كل منهما بترتيب إنشائه."""
    return [*locked_letters(condition, kind=Kind.START), *locked_letters(condition & ~Q(kind=Kind.START))]


def carries_reference(letter) -> bool:
    return letter.defers_commission_ref and any(
        templating.carries_reference(text) for text in (letter.addressee, letter.subject, letter.body)
    )


def printed_source(letter) -> Entry | None:
    """الوارد المكلِّف الذي سيُطبع مرجعه في الكتاب عند ترقيمه، أو None. والمهمة مقفلة. والعبارة المحايدة لا تدل على وارد."""
    if not carries_reference(letter) or letter.deferred_reference in (None, NEUTRAL_REFERENCE):
        return None
    return Entry.objects.filter(engagement=letter.engagement_id, is_commission=True).first()
