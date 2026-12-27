"""إحالة الوارد لموظف واحد من القسم بتوجيه ومهلة اختياريين (docs/specs/correspondence.md §8.2 و§10).

الإحالة لا تتغير: تغيير الموظف أو التوجيه أو المهلة إحالة جديدة تصير هي القائمة، ويبقى تاريخها كله.
ومن كانت له الإحالة السابقة تسقط رؤيته بها، لأن الرؤية من الإحالة القائمة وحدها (`access.visible_entries`).
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from apps.accounts.eligibility import DIVISION_STAFF_ROLES, register_scope
from apps.accounts.models import User, users_with_permission_q
from apps.correspondence.common import card_number_message, clean_text, locked_entry, record, refuse_archived
from apps.correspondence.models import MAX_INSTRUCTIONS_LENGTH, Direction, Referral, Status
from apps.correspondence.numbering import today
from apps.notifications.service import notify_correspondence_referred
from apps.workpapers.evidence import contains_pan

REFERABLE_STATUSES = (Status.REGISTERED, Status.REFERRED)
STALE = "stale"


def assignable(user):
    """من يحيل إليهم المستخدم: للمدير ومعاونه كل حساب فعّال يرى السجل، ولمسؤول الشعبة أعضاء شعبته ومنهم هو، ولا أحد لغيرهم."""
    users = (
        User.objects.filter(users_with_permission_q("correspondence.view"), is_active=True, is_deleted=False)
        .order_by("full_name", "username")
        .distinct()
    )
    scope = register_scope(user)
    if scope == "all":
        return users
    if scope == "division" and user.division:
        return users.filter(division=user.division, role__code__in=DIVISION_STAFF_ROLES)
    return users.none()


def can_refer(user, entry) -> bool:
    """هل تُعرض إحالة القيد؛ و`refer` تعيد الفحص على الصف المقفل."""
    return entry.direction == Direction.INCOMING and entry.status in REFERABLE_STATUSES and is_referrer(user)


def refer(entry_id, *, assignee, instructions, due_on, seen_referral_id, actor, ip) -> Referral:
    """يحيل الوارد، أو يعيد إحالته. `seen_referral_id` الإحالة التي رآها من يحيل، فلا تُلغى إحالة لم يرها."""
    with transaction.atomic():
        entry = locked_entry(actor, entry_id, direction=Direction.INCOMING)
        if not is_referrer(actor):
            raise PermissionDenied
        refuse_archived(entry)
        if entry.status not in REFERABLE_STATUSES:
            raise ValidationError(closed_message())
        if str(seen_referral_id or "") != str(entry.current_referral_id or ""):
            raise ValidationError(_("أُحيل هذا القيد بعد فتح النافذة، فلم تُنفَّذ إحالتك. راجع الإحالة الحالية قبل المتابعة."), code=STALE)
        assignee = assignable(actor).filter(pk=getattr(assignee, "pk", None)).first()
        instructions = _checked(assignee, instructions, due_on)
        previous = entry.current_referral
        referral = Referral.objects.create(
            entry=entry, assignee=assignee, division=assignee.division, instructions=instructions, due_on=due_on, referred_by=actor
        )
        entry.status, entry.current_referral = Status.REFERRED, referral
        entry.save()
        record(
            "incoming_referred",
            entry,
            actor,
            ip,
            referral_id=str(referral.pk),
            assignee_id=str(assignee.pk),
            due_on=due_on.isoformat() if due_on else None,
            previous_assignee_id=str(previous.assignee_id) if previous else None,
        )
        notify_correspondence_referred(entry, actor=actor)
    return referral


def closed_message():
    return _("هذا القيد مغلق، فلا يُحال. أعد فتحه أولاً.")


def is_referrer(user) -> bool:
    """صلاحية الإحالة لمن له من يحيل إليه؛ منحها لغير المدير ومعاونه ومسؤول الشعبة لا يوسّع نطاقه (§10)."""
    return user.has_permission("correspondence.refer") and register_scope(user) in ("all", "division")


def _checked(assignee, instructions, due_on) -> str:
    """التوجيه بعد فحصه، أو الأخطاء كلها معاً باسم حقلها."""
    instructions, errors = clean_text(instructions), {}
    if assignee is None:  # رسالة واحدة للمعطّل ومن خارج النطاق ومن لا وجود له
        errors["assignee"] = _("اختر من القائمة موظفاً تحيل إليه.")
    if due_on is not None and due_on < today():
        errors["due_on"] = _("المهلة لا تكون في الماضي.")
    if len(instructions) > MAX_INSTRUCTIONS_LENGTH:
        errors["instructions"] = _("التوجيه أطول من 1000 حرف.")
    elif contains_pan(instructions):
        errors["instructions"] = card_number_message()
    if errors:
        raise ValidationError(errors)
    return instructions
