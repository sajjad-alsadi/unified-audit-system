"""سجل التنقل الواحد (P3-أ، tasks/plan-ui-shell-interaction.md).

مصدر وحيد لعناصر القائمة الجانبية وفتات المسار؛ التصفية بالصلاحيات المسمّاة على الخادم
(إخفاء عنصر ليس ضابطاً؛ الضابط الفعلي يبقى في كل عرض)، ولا يُكتب رابط تنقل يدوياً في القوالب.
"""
from dataclasses import dataclass

from django.urls import reverse
from django.utils.translation import gettext_lazy as _

GROUP_OPERATIONS = "operations"
GROUP_FOLLOWUP = "followup"
GROUP_ADMIN = "admin"

GROUP_LABELS = {
    GROUP_OPERATIONS: _("العمليات"),
    GROUP_FOLLOWUP: _("المتابعة"),
    GROUP_ADMIN: _("الإدارة والرقابة"),
}


@dataclass(frozen=True)
class NavItem:
    key: str
    label: object  # نص كسول مترجم
    url_name: str
    icon: str
    group: str
    permission: str = ""  # صلاحية مسمّاة؛ فارغ = متاح لكل مستخدم مسجّل
    role: str = ""  # استثناء قائم: «ملاحظات جهتي» تُحدَّد بدور الجهة لا بصلاحية (لا صلاحية للجهة في seed_roles)
    apps: tuple = ()  # أسماء التطبيقات التي يُعدّ العنصر نشطاً فيها
    url_names: tuple = ()  # إن وُجدت تضيّق التطابق على هذه المسارات (للعناصر المشتركة بتطبيق واحد)
    superuser: bool = True  # False: يظهر لـsuperuser بالصلاحية الفعلية وحدها (صلاحيات سجل البريد لأدوار بعينها)
    mobile: int = 99  # أولوية شريط الجوال: الأصغر أولاً؛ أول أربعة مسموحة تظهر في الشريط والباقي في «المزيد»


NAV_ITEMS = (
    NavItem("dashboard", _("لوحة المؤشرات"), "core:dashboard", "layout-dashboard", GROUP_OPERATIONS, apps=("core",), mobile=1),
    NavItem("universe", _("عالم التدقيق"), "universe:entity_list", "building-2", GROUP_OPERATIONS, "universe.view", apps=("universe",), mobile=9),
    NavItem("planning", _("الخطة السنوية"), "planning:plan_list", "calendar-days", GROUP_OPERATIONS, "plan.view", apps=("planning",), mobile=10),
    NavItem("engagements", _("مهام التدقيق"), "engagements:engagement_list", "clipboard-check", GROUP_OPERATIONS, "engagement.view_all", apps=("engagements", "workpapers", "rcm", "sampling", "txn_analysis"), mobile=3),
    NavItem("tasks", _("مهامي"), "tasks:my_tasks", "list-checks", GROUP_OPERATIONS, "task.execute", apps=("tasks",), mobile=2),
    NavItem("correspondence", _("سجل البريد"), "correspondence:entry_list", "mail", GROUP_OPERATIONS, "correspondence.view", apps=("correspondence",), mobile=11, superuser=False),
    NavItem("findings", _("متابعة الملاحظات"), "findings:followup_list", "file-search", GROUP_FOLLOWUP, "reports.view_all", apps=("findings",), mobile=4),
    NavItem("responses", _("ملاحظات جهتي"), "responses:my_findings", "inbox", GROUP_FOLLOWUP, role="auditee", apps=("responses",), mobile=2),
    NavItem("periodic_review", _("الأعمال الرقابية الدورية"), "periodic_review:list", "calendar-sync", GROUP_ADMIN, "dashboard.view", apps=("periodic_review",),
            url_names=("list", "create", "edit", "export"), mobile=11),
    NavItem("advances", _("السلف والمعاملات المالية"), "periodic_review:advances", "banknote", GROUP_ADMIN,
            "advance.view", apps=("periodic_review",), mobile=12,
            url_names=("advances", "advance", "advance_create", "advance_action", "advance_export",
                       "entries", "entries_export", "transactions", "transactions_export", "legacy", "legacy_export")),
    NavItem("auditlog", _("سجل التدقيق"), "auditlog:list", "shield-check", GROUP_ADMIN, "auditlog.view", apps=("auditlog",), mobile=5),
    NavItem("ops", _("الصحة التشغيلية"), "ops:health", "heart-pulse", GROUP_ADMIN, "system.health_view", apps=("ops",), mobile=6),
    NavItem("retention_register", _("سجل الاحتفاظ"), "retention:register", "archive", GROUP_ADMIN, "retention.review", apps=("retention",), url_names=("register",), mobile=12),
    NavItem("retention_requests", _("طلبات الإتلاف"), "retention:requests", "trash-2", GROUP_ADMIN, "retention.review", apps=("retention",), url_names=("requests", "request_create", "request_approve", "request_reject", "request_execute"), mobile=13),
    NavItem("retention_records", _("سجل الإتلاف"), "retention:records", "file-x", GROUP_ADMIN, "retention.review", apps=("retention",), url_names=("records",), mobile=14),
    NavItem("admin_users", _("الإدارة"), "accounts:admin_users", "users-round", GROUP_ADMIN, "users.manage", mobile=7),
    NavItem("settings", _("الإعدادات"), "app_settings:page", "sliders-horizontal", GROUP_ADMIN, "settings.edit", apps=("app_settings",), mobile=8),
)

# صفحات لها فتات مسار بلا عنصر في القائمة (الجرس العلوي هو بابها)
CRUMB_ONLY = {"notifications": _("التنبيهات"), "reports": _("التقارير الدورية")}


def _allowed_codes(user):
    """رموز صلاحيات المستخدم باستعلام واحد (بدل استعلام لكل عنصر)."""
    if user.is_superuser:
        return None  # None = كل شيء
    if getattr(user, "role_id", None) is None:
        return set()
    return set(user._permission_codes())  # صلاحيات الدور والمنح المباشر للمستخدم


def _permitted(item, user, codes):
    if item.role and not (user.role_id and user.role.code == item.role):
        return False
    if codes is None and not item.superuser:
        return user.has_permission(item.permission)
    return not item.permission or codes is None or item.permission in codes


def nav_for(user):
    """مجموعات القائمة المسموحة للمستخدم: [(مفتاح المجموعة، تسميتها، [عناصر])] بلا مجموعات فارغة."""
    if not getattr(user, "is_authenticated", False):
        return []
    codes = _allowed_codes(user)
    groups = []
    for key, label in GROUP_LABELS.items():
        items = [i for i in NAV_ITEMS if i.group == key and _permitted(i, user, codes)]
        if items:
            groups.append({"key": key, "label": label, "items": items})
    return groups


MOBILE_PRIMARY = 4


def mobile_split(groups):
    """يقسم العناصر المسموحة إلى (أساسية في الشريط السفلي، الباقي في «المزيد») بحسب `mobile`."""
    flat = sorted((i for g in groups for i in g["items"]), key=lambda i: i.mobile)
    return flat[:MOBILE_PRIMARY], flat[MOBILE_PRIMARY:]


def resolve(item):
    return reverse(item.url_name)


def is_current(item, app_name, url_name):
    if item.key == "admin_users":
        return app_name == "accounts" and bool(url_name) and url_name.startswith("admin_")
    if app_name not in item.apps:
        return False
    return not item.url_names or url_name in item.url_names


def label_for_app(app_name, url_name=""):
    """تسمية فتات المسار: عنصر القائمة الذي تتبعه الصفحة، وإلا أول عنصر ينتمي إلى التطبيق."""
    items = [i for i in NAV_ITEMS if app_name in i.apps]
    if items:
        return next((i for i in items if is_current(i, app_name, url_name)), items[0]).label
    return CRUMB_ONLY.get(app_name, "")
