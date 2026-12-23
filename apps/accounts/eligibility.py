"""أهلية الأدوار لصلاحيات سجل البريد ونطاق قراءته (docs/specs/correspondence.md §5.2 و§10، PRD 9.2).

قرار الأهلية مركزي هنا وحده: الشاشات والخدمات تفحص الصلاحيات المسمّاة و`register_scope`، ولا تقارن رموز الأدوار.
صلاحية مُنحت لغير المؤهل (بمنح شخصي أو على دوره) لا تعمل.
"""
from django.utils.translation import gettext_lazy as _

REGISTER_PREFIX = "correspondence."
REGISTER_ROLES = frozenset({"head", "supervisor", "auditor"})
NARROWER_ROLES = {
    "correspondence.review": frozenset({"head", "supervisor"}),
    "correspondence.approve": frozenset({"head"}),
    "correspondence.templates_manage": frozenset({"head"}),
}
SCOPE_BY_ROLE = {"head": "all", "supervisor": "division", "auditor": "member"}
# من يُعدّ عضواً في شعبته؛ المدير ومعاونه لا، ولو بقيت على الحساب شعبة سابقة
DIVISION_STAFF_ROLES = frozenset(role for role, scope in SCOPE_BY_ROLE.items() if scope != "all")
# مسؤولو الشعب: من نطاقهم شعبتهم، وهم من يوقّع كتبها ويراجع كتاب المدير
DIVISION_HEAD_ROLES = frozenset(role for role, scope in SCOPE_BY_ROLE.items() if scope == "division")


def eligible_roles(code: str) -> frozenset[str] | None:
    """الأدوار التي تعمل لها الصلاحية؛ None تعني بلا قيد."""
    if not code.startswith(REGISTER_PREFIX):
        return None
    return NARROWER_ROLES.get(code, REGISTER_ROLES)


def role_is_eligible(role_code: str | None, code: str) -> bool:
    """هل تعمل الصلاحية لهذا الدور أصلاً، مُنحت له أم لم تُمنح؟ None: مستخدم بلا دور."""
    roles = eligible_roles(code)
    return roles is None or role_code in roles


def inert_reason(role_code: str | None, code: str):
    """لماذا لا تعمل صلاحية ممنوحة لهذا الدور، أو None إن كانت تعمل."""
    return None if role_is_eligible(role_code, code) else _("الدور غير مؤهل لهذه الصلاحية")


def register_scope(user) -> str | None:
    """نطاق قراءة السجل بحسب الدور؛ لا يتسع بصلاحية ممنوحة، وNone لمن لا يملك العرض."""
    if not user.has_permission("correspondence.view"):
        return None
    return SCOPE_BY_ROLE[user.role.code]
