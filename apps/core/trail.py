"""آباء كل صفحة داخلية: مصدر واحد لرابط الرجوع في رأس الصفحة ولمسار التنقل العلوي.

المسار منطقي لا سجل متصفح، فيعمل من رابط مباشر. لا يُعرض إلا ما يملك القارئ صلاحيته (الضابط الفعلي يبقى في كل عرض).
"""
from dataclasses import dataclass

from django.urls import reverse
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from apps.core.templatetags.ui import display_name


@dataclass(frozen=True)
class Crumb:
    label: object
    url_name: str
    permission: str = ""  # صلاحية العرض المقصود نفسها؛ فارغ = متاح لكل مستخدم مسجّل
    pk: object = None
    tab: str = ""

    @property
    def url(self):
        url = reverse(self.url_name, args=[self.pk] if self.pk else [])
        return f"{url}?tab={self.tab}" if self.tab else url


ENGAGEMENTS = Crumb(_("مهام التدقيق"), "engagements:engagement_list", "engagement.view_all")
PLANS = Crumb(_("الخطة السنوية"), "planning:plan_list", "plan.view")
ENTITIES = Crumb(_("عالم التدقيق"), "universe:entity_list", "universe.view")
TASKS = Crumb(_("مهامي"), "tasks:my_tasks", "task.execute")
MY_FINDINGS = Crumb(_("ملاحظات جهتي"), "responses:my_findings")
REVIEWS = Crumb(_("الأعمال الرقابية الدورية"), "periodic_review:list", "dashboard.view")
ADVANCES = Crumb(_("السلف والمعاملات المالية"), "periodic_review:advances", "advance.view")
AUDIT_LOG = Crumb(_("سجل التدقيق"), "auditlog:list", "auditlog.view")
USERS = Crumb(_("إدارة المستخدمين"), "accounts:admin_users", "users.manage")
PROFILE = Crumb(_("الملف الشخصي"), "accounts:profile")
REPORTS = Crumb(_("التقارير الدورية"), "reports:list", "reports.view_all")
MAIL = Crumb(_("سجل البريد"), "correspondence:entry_list", "correspondence.view")
MAIL_ARCHIVE = Crumb(_("أرشيف سجل البريد"), "correspondence:archive", "correspondence.view")
MAIL_GAPS = Crumb(_("نواقص الكتب"), "correspondence:gap_list", "correspondence.view")
MAIL_TEMPLATES = Crumb(_("قوالب الكتب"), "correspondence:template_list", "correspondence.templates_manage")
IMPORTS = Crumb(_("ترحيل الملاحظات من Excel"), "reports:import_dashboard", "report.import_run")
RCM_LIBRARY = Crumb(_("مكتبة قوالب RCM"), "rcm:template_list", "rcm.review")
BATCHES = Crumb(_("دفعات المعاملات"), "txn_analysis:batch_list", "finding.write")


def _engagement(engagement, tab=""):
    label = gettext("مهمة %(number)s") % {"number": engagement.engagement_number}
    return [ENGAGEMENTS, Crumb(label, "engagements:engagement_detail", "engagement.view_all", engagement.pk, tab)]


def _finding(finding):
    label = gettext("ملاحظة %(number)s") % {"number": finding.finding_number}
    return [*_engagement(finding.engagement, "findings"), Crumb(label, "findings:finding_detail", "engagement.view_all", finding.pk)]


def _auditee_finding(finding):
    label = gettext("ملاحظة %(number)s") % {"number": finding.finding_number}
    return [MY_FINDINGS, Crumb(label, "responses:auditee_finding_detail", pk=finding.pk)]


def _response(c):
    finding = c["finding"]
    return _finding(finding) if c["request"].user.has_permission("engagement.view_all") else _auditee_finding(finding)


def _workpaper(workpaper, engagement):
    return [*_engagement(engagement, "workpapers"), Crumb(display_name(workpaper), "workpapers:workpaper_detail", "engagement.view_all", workpaper.pk)]


def _plan(plan):
    return [PLANS, Crumb(display_name(plan), "planning:plan_detail", "plan.view", plan.pk)]


def _entity(entity):
    return [ENTITIES, Crumb(display_name(entity), "universe:entity_detail", "universe.view", entity.pk)]


def _report(report):
    return [REPORTS, Crumb(str(report), "reports:report_detail", "reports.view_all", report.pk)]


def _advance(advance):
    label = gettext("سلفة %(number)s") % {"number": f"{advance.number} / {advance.year}"}
    return [ADVANCES, Crumb(label, "periodic_review:advance", "advance.view", advance.pk)]


def _mail_archive(year):
    return Crumb(gettext("أرشيف سنة %(year)s") % {"year": year}, "correspondence:archive_year", "correspondence.view", year)


def _entry(entry):
    # بلا موضوع ولا جهة: قد يكون القيد «سري للغاية»
    return [MAIL, Crumb(str(entry), "correspondence:entry_detail", "correspondence.view", entry.pk)]


def _template_version(version):
    label = gettext("النسخة %(number)s") % {"number": version.version_no}
    return [MAIL, MAIL_TEMPLATES, Crumb(label, "correspondence:template_detail", "correspondence.templates_manage", version.pk)]


# الصفحة ← آباؤها من الجذر إلى الأقرب، من سياق العرض. صفحات رأس القسم غير مذكورة: لا أب لها.
PARENTS = {
    "accounts:admin_user_create": lambda c: [USERS],
    "accounts:admin_roles": lambda c: [USERS],
    "accounts:admin_access_requests": lambda c: [USERS],
    "accounts:password_change": lambda c: [PROFILE],
    "auditlog:detail": lambda c: [AUDIT_LOG],
    "auditlog:object_history": lambda c: [AUDIT_LOG],
    "correspondence:archive_year": lambda c: [MAIL, MAIL_ARCHIVE],
    "correspondence:entry_detail": lambda c: [MAIL, MAIL_ARCHIVE, _mail_archive(c["entry"].year)] if c["archived"] else [MAIL],
    "correspondence:gap_dismiss": lambda c: [MAIL, MAIL_GAPS],
    "correspondence:gap_list": lambda c: [MAIL],
    "correspondence:incoming_create": lambda c: [MAIL],
    "correspondence:incoming_edit": lambda c: _entry(c["entry"]),
    "correspondence:incoming_refer": lambda c: _entry(c["entry"]),
    "correspondence:letter_create": lambda c: [MAIL],
    "correspondence:letter_edit": lambda c: _entry(c["entry"]),
    "correspondence:opening": lambda c: [MAIL],
    "correspondence:ready_create": lambda c: [MAIL],
    "correspondence:ready_edit": lambda c: _entry(c["entry"]),
    "correspondence:register_form": lambda c: [MAIL],
    "correspondence:register_pdf": lambda c: [MAIL],
    "correspondence:template_detail": lambda c: [MAIL, MAIL_TEMPLATES],
    "correspondence:template_edit": lambda c: _template_version(c["version"]),
    "correspondence:template_list": lambda c: [MAIL],
    "engagements:engagement_create": lambda c: [ENGAGEMENTS],
    "engagements:engagement_detail": lambda c: [ENGAGEMENTS],
    "engagements:engagement_edit": lambda c: _engagement(c["engagement"]),
    "engagements:work_program": lambda c: _engagement(c["engagement"], "program"),
    "findings:finding_create": lambda c: _engagement(c["engagement"], "findings"),
    "findings:finding_detail": lambda c: _engagement(c["engagement"], "findings"),
    "findings:finding_edit": lambda c: _finding(c["finding"]),
    "findings:recommendation_edit": lambda c: _finding(c["finding"]),
    "periodic_review:advance_create": lambda c: [ADVANCES],
    "periodic_review:advance": lambda c: [ADVANCES],
    "periodic_review:advance_action": lambda c: _advance(c["advance"]),
    "periodic_review:inbox": lambda c: [MY_FINDINGS],
    "periodic_review:create": lambda c: [REVIEWS],
    "periodic_review:edit": lambda c: [REVIEWS],
    "planning:plan_create": lambda c: [PLANS],
    "planning:plan_detail": lambda c: [PLANS],
    "planning:plan_edit": lambda c: _plan(c["plan"]),
    "planning:item_create": lambda c: _plan(c["plan"]),
    "planning:item_edit": lambda c: _plan(c["plan"]),
    "rcm:template_list": lambda c: [ENGAGEMENTS],
    "rcm:version_detail": lambda c: [ENGAGEMENTS, RCM_LIBRARY],
    "rcm:engagement_rcm": lambda c: _engagement(c["engagement"]),
    "rcm:failure_report": lambda c: [ENGAGEMENTS, RCM_LIBRARY],
    "reports:report_create": lambda c: [REPORTS],
    "reports:report_detail": lambda c: [REPORTS],
    "reports:report_details_edit": lambda c: _report(c["report"]),
    "reports:annual_opinion_write": lambda c: _report(c["report"]),
    "reports:distribution_password": lambda c: _report(c["distribution"].version.report),
    "reports:role_exchange": lambda c: [REPORTS],
    "reports:text_list": lambda c: [REPORTS],
    "reports:import_dashboard": lambda c: [REPORTS],
    "reports:import_batch": lambda c: [REPORTS, IMPORTS],
    "reports:kpi_dashboard": lambda c: [REPORTS],
    "reports:management_pack": lambda c: [REPORTS],
    "responses:auditee_finding_detail": lambda c: [MY_FINDINGS],
    "responses:response_create": lambda c: _auditee_finding(c["finding"]),
    "responses:response_detail": _response,
    "sampling:run_list": lambda c: [ENGAGEMENTS],
    "sampling:run_create": lambda c: _engagement(c["engagement"]),
    "sampling:run_detail": lambda c: _engagement(c["run"].engagement),
    "tasks:task_create": lambda c: _engagement(c["engagement"], "tasks"),
    "tasks:task_edit": lambda c: _engagement(c["engagement"], "tasks"),
    "txn_analysis:rule_list": lambda c: [ENGAGEMENTS, BATCHES],
    "txn_analysis:batch_list": lambda c: [ENGAGEMENTS],
    "txn_analysis:import_create": lambda c: [ENGAGEMENTS, BATCHES],
    "txn_analysis:batch_detail": lambda c: _engagement(c["batch"].engagement),
    "txn_analysis:exemption_convert": lambda c: [
        *_engagement(c["engagement"]),
        Crumb(gettext("دفعة معاملات"), "txn_analysis:batch_detail", "finding.write", c["exemption"].batch_id),
    ],
    "universe:entity_create": lambda c: [ENTITIES],
    "universe:entity_detail": lambda c: [ENTITIES],
    "universe:entity_edit": lambda c: _entity(c["entity"]),
    "universe:assessment_create": lambda c: _entity(c["entity"]),
    "workpapers:workpaper_create": lambda c: _engagement(c["engagement"], "program"),
    "workpapers:workpaper_detail": lambda c: _engagement(c["engagement"], "workpapers"),
    "workpapers:workpaper_edit": lambda c: _workpaper(c["workpaper"], c["engagement"]),
}


def page_trail(context):
    """آباء الصفحة الحالية المسموحة لقارئها، من الجذر إلى الأقرب (فارغة لصفحات رأس الأقسام والأخطاء)."""
    request = context.get("request")
    match = getattr(request, "resolver_match", None)
    build = PARENTS.get(getattr(match, "view_name", None))
    if build is None or not request.user.is_authenticated:
        return []
    try:
        crumbs = build(context)
    except KeyError:  # صفحة خطأ (403/404) تُعرض على المسار نفسه بلا كائنات العرض
        return []
    return [c for c in crumbs if not c.permission or request.user.has_permission(c.permission)]
