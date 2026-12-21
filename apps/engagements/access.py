"""فحوص موحّدة لنطاق الكتابة على مهمة التدقيق (PRD 9.1، 9.3؛ ع-06، ع-07).

تُستعمل في كل واجهة تضيف أو تعدّل بيانات داخل مهمة، بدل get_object_or_404(Engagement, pk)
المجرّد، حتى لا يكتب مستخدم في مهمة خارج نطاقه أو في مهمة منتهية أو محذوفة.
"""

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from apps.engagements.models import Engagement, EngagementStatus

NON_TERMINAL_STATUSES = frozenset(
    {
        EngagementStatus.PLANNED,
        EngagementStatus.IN_PROGRESS,
        EngagementStatus.UNDER_REVIEW,
        EngagementStatus.REPORTING,
    }
)


def role_code(user):
    """رمز دور المستخدم أو "" لمن لا دور له، بدل user.role.code الذي يعطي خطأ 500 (ن-35)."""
    role = getattr(user, "role", None)
    return role.code if role else ""


_role = role_code


def is_member(user, engagement):
    return engagement.members.filter(user=user).exists()


def is_working_member(user, engagement):
    """عضو يحق له العمل في المهمة (م-20، PRD 4.6).

    بوابة البدء تشترط إقرار كل الأعضاء الموجودين عند البدء؛ ومن أُسند بعد بدء التنفيذ
    لا يعمل حتى يوقّع إقرار استقلاليته.
    """
    member = engagement.members.filter(user=user).first()
    if member is None:
        return False
    if engagement.started_at is not None and member.assigned_at > engagement.started_at:
        return engagement.independence_declarations.filter(member=member).exists()
    return True


def can_write_engagement(user, engagement):
    """الكتابة داخل المهمة: مدير القسم، أو مسؤول الشعبة نفسها أو العضو، أو مدقق عضو في الفريق."""
    if not getattr(user, "is_authenticated", False) or engagement.is_deleted:
        return False
    role = _role(user)
    if role == "head":
        return True
    if role == "supervisor":
        return engagement.division == user.division or is_working_member(user, engagement)
    if role == "auditor":
        return is_working_member(user, engagement)
    return False


def can_modify_engagement(user, engagement):
    """تعديل المهمة نفسها وفريقها وبرنامجها: مدير القسم، أو المشرف الرئيسي، أو مسؤول الشعبة نفسها."""
    if not getattr(user, "is_authenticated", False) or engagement.is_deleted:
        return False
    role = _role(user)
    if role == "head":
        return True
    if role == "supervisor":
        return engagement.lead_supervisor_id == user.pk or engagement.division == user.division
    return False


def engagement_for_write(user, pk, *, allow_terminal=False):
    """يعيد المهمة إن كانت غير محذوفة، وغير منتهية (ما لم يُسمح)، وضمن نطاق كتابة المستخدم؛ وإلا يرفض."""
    engagement = get_object_or_404(Engagement, pk=pk, is_deleted=False)
    if not can_write_engagement(user, engagement):
        raise PermissionDenied
    if not allow_terminal and engagement.status not in NON_TERMINAL_STATUSES:
        raise PermissionDenied
    return engagement
