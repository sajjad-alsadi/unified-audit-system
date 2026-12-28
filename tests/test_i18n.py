import ast
import re
from pathlib import Path

import polib

from django.conf import settings
from django.template.base import Lexer, TokenType
from django.test import TestCase
from django.utils import translation
from django.utils.translation import trim_whitespace

from apps.accounts.forms import LoginForm
from apps.accounts.models import Division

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now

REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = REPO_ROOT / "locale" / "en" / "LC_MESSAGES" / "django.po"
TRANSLATION_CALL_NAMES = {"gettext", "gettext_lazy", "ugettext", "ugettext_lazy", "_"}


def translatable_strings_in_python():
    strings = []
    for path in sorted((REPO_ROOT / "apps").rglob("*.py")):
        if "migrations" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name not in TRANSLATION_CALL_NAMES:
                continue
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.strip():
                    strings.append(arg.value)
    return strings


def blocktranslate_msgid(tag_options, content):
    """يُعيد إنتاج msgid كما يبنيها وسم blocktranslate في Django نفسه."""
    tokens = [t for t in Lexer(content).tokenize() if t.token_type in (TokenType.TEXT, TokenType.VAR)]
    msg = "".join(
        t.contents.replace("%", "%%") if t.token_type == TokenType.TEXT else "%%(%s)s" % t.contents
        for t in tokens
    )
    if "trimmed" in tag_options.split():
        msg = trim_whitespace(msg)
    return msg


def template_tag_msgid(literal):
    """msgid كما يبحث عنه وسم translate: Django يضاعف «%» في النص الحرفي قبل البحث ثم يستعيدها (Variable.resolve)."""
    return literal.replace("%", "%%")


def translatable_strings_in_templates():
    strings = []
    blocktranslate_pattern = re.compile(
        r"{%\s*block(?:translate|trans)\b([^%]*)%}(.*?){%\s*endblock(?:translate|trans)\s*%}",
        re.DOTALL,
    )
    for path in sorted((REPO_ROOT / "templates").rglob("*.html")):
        source = path.read_text(encoding="utf-8")
        for match in re.finditer(r"{%\s*trans(?:late)?\s+(['\"])(.*?)\1", source):
            strings.append((path.name, template_tag_msgid(match.group(2))))
        for match in blocktranslate_pattern.finditer(source):
            strings.append((path.name, blocktranslate_msgid(match.group(1), match.group(2))))
    return strings


class CatalogCoverageTests(TestCase):
    """حارس فجوات الترجمة: كل نص مُترجَم في الكود يجب أن يكون في الكتالوج."""

    def test_catalog_covers_every_translatable_string(self):
        catalog = {entry.msgid for entry in polib.pofile(str(CATALOG_PATH))}
        missing = [s for s in translatable_strings_in_python() if s not in catalog]
        missing += [f"{name}: {s}" for name, s in translatable_strings_in_templates() if s not in catalog]
        self.assertEqual(missing, [])

    def test_catalog_has_no_empty_translations(self):
        empty = [entry.msgid for entry in polib.pofile(str(CATALOG_PATH)) if not entry.msgstr.strip()]
        self.assertEqual(empty, [])

    def test_catalog_has_no_template_variables(self):
        """المتغير في الكتالوج %(x)s؛ و{{ x }} يظهر للمستخدم حرفياً."""
        broken = [
            entry.msgid
            for entry in polib.pofile(str(CATALOG_PATH))
            if any("{{" in text for text in (entry.msgid, entry.msgid_plural, entry.msgstr, *entry.msgstr_plural.values()))
        ]
        self.assertEqual(broken, [])


class PercentSignTemplateStringsTests(TestCase):
    """نصوص القوالب الحاوية «%» تُترجَم فعلاً على صفحات الإنكليزية (tasks/plan-remaining-work.md S2).

    كان الكتالوج يخزّن مفتاحها بـ«%» مفردة بينما يبحث وسم translate عن «%%»، فبقيت عربية على /en/ بلا أي خطأ ظاهر.
    """

    def percent_strings(self):
        found = {}
        for name, msgid in translatable_strings_in_templates():
            if "%%" in msgid.replace("%%(", ""):
                found.setdefault(msgid, name)
        return found

    def test_there_are_percent_strings_to_guard(self):
        self.assertGreaterEqual(len(self.percent_strings()), 6)

    def test_every_percent_string_renders_translated_in_english(self):
        from django.template import Context, Template

        untranslated = []
        with translation.override("en"):
            for msgid, name in self.percent_strings().items():
                arabic = msgid.replace("%%", "%")
                rendered = Template('{% load i18n %}{% translate "' + arabic + '" %}').render(Context())
                if rendered == arabic:
                    untranslated.append(f"{name}: {arabic}")
        self.assertEqual(untranslated, [], "نصوص قالب بـ«%» بقيت عربية على /en/: مفتاح الكتالوج يلزمه «%%»")

    def test_arabic_keeps_the_source_text(self):
        from django.template import Context, Template

        with translation.override("ar"):
            self.assertEqual(
                Template('{% load i18n %}{% translate "مستوى الثقة (%)" %}').render(Context()), "مستوى الثقة (%)"
            )


class AuthShellPasswordLabelsTests(TestCase):
    """صدفة المصادقة تحمل تسميات مؤشر القوة مترجمة كما في الصدفة الرئيسية (S2)، فلا تبقى عربية في /en/."""

    def test_login_shell_carries_strength_labels_in_both_languages(self):
        self.assertContains(self.client.get("/login/"), 'data-pw-labels="ضعيفة جداً,ضعيفة,متوسطة,قوية,قوية جداً"')
        self.assertContains(
            self.client.get("/en/login/"), 'data-pw-labels="Very weak,Weak,Medium,Strong,Very strong"'
        )


class I18nTests(BaseUserTestCase):
    def test_display_name_filter_respects_active_language(self):
        from types import SimpleNamespace

        from apps.core.templatetags.ui import display_name

        obj = SimpleNamespace(name_ar="مهمة تجريبية", name_en="Sample Engagement")
        with translation.override("en"):
            self.assertEqual(display_name(obj), "Sample Engagement")
        with translation.override("ar"):
            self.assertEqual(display_name(obj), "مهمة تجريبية")
        partial = SimpleNamespace(name_ar="عربي فقط")
        self.assertEqual(display_name(partial), "عربي فقط")
        self.assertEqual(display_name(None), "")

    def test_lazy_labels_translate_in_english(self):
        with translation.override("en"):
            self.assertEqual(str(LoginForm().fields["username"].label), "Username")
            self.assertEqual(str(LoginForm().fields["password"].label), "Password")
            self.assertEqual(str(Division.FINANCIAL_AUDIT.label), "Financial Audit Division")
        with translation.override("ar"):
            self.assertEqual(str(LoginForm().fields["username"].label), "اسم المستخدم")

    def test_login_page_renders_in_both_languages(self):
        ar = self.client.get("/login/")
        self.assertContains(ar, "تسجيل الدخول")
        self.assertContains(ar, 'dir="rtl"')
        self.assertContains(ar, 'lang="ar"')
        en = self.client.get("/en/login/")
        self.assertContains(en, "Sign in")
        self.assertContains(en, "Username")
        self.assertContains(en, 'dir="ltr"')
        self.assertContains(en, 'lang="en"')
        self.assertNotContains(en, "تسجيل الدخول")

    def test_english_dashboard_and_notice(self):
        user = make_user("i18n_user")
        enable_mfa(user)
        self.client.post("/en/login/", {"username": "i18n_user", "password": TEST_PASSWORD})
        self.client.post("/en/login/totp/", {"code": totp_now(user)})
        response = self.client.get("/en/")
        self.assertContains(response, "Dashboard")
        self.assertContains(response, "Secure-use policy notice")

    def test_engagements_module_translates_in_english(self):
        from apps.engagements.models import EngagementMember, EngagementStatus, ProgramStatus

        with translation.override("en"):
            self.assertEqual(str(EngagementStatus.PLANNED.label), "Planned")
            self.assertEqual(str(EngagementStatus.IN_PROGRESS.label), "In progress")
            self.assertEqual(str(EngagementStatus.UNDER_REVIEW.label), "Under review")
            self.assertEqual(str(EngagementStatus.REPORTING.label), "Reporting")
            self.assertEqual(str(EngagementStatus.COMPLETED.label), "Completed")
            self.assertEqual(str(EngagementStatus.CANCELLED.label), "Cancelled")
            self.assertEqual(str(ProgramStatus.DRAFT.label), "Draft")
            self.assertEqual(str(ProgramStatus.APPROVED.label), "Approved")
            self.assertEqual(str(EngagementMember.TeamRole.MEMBER.label), "Team member")
            with translation.override("ar"):
                self.assertEqual(str(EngagementStatus.PLANNED.label), "مخططة")

    def test_tasks_module_translates_in_english(self):
        from django.utils.translation import gettext

        from apps.tasks.models import Status

        with translation.override("en"):
            self.assertEqual(str(Status.ASSIGNED.label), "Assigned")
            self.assertEqual(str(Status.IN_PROGRESS.label), "In progress")
            self.assertEqual(str(Status.BLOCKED.label), "Blocked")
            self.assertEqual(str(Status.DONE.label), "Done")
            self.assertEqual(str(Status.CANCELLED.label), "Cancelled")
            self.assertEqual(gettext("مهامي"), "My tasks")
            self.assertEqual(gettext("متأخرة"), "Overdue")
            self.assertEqual(gettext("عرض اللوحة (Kanban)"), "Board view (Kanban)")
            self.assertEqual(gettext("المتأخرة فقط"), "Overdue only")
        with translation.override("ar"):
            self.assertEqual(str(Status.ASSIGNED.label), "مُسندة")

    def test_planning_module_translates_in_english(self):
        from django.utils.translation import gettext

        from apps.planning.forms import AnnualPlanForm, PlanItemForm
        from apps.planning.models import AuditMethod, AuditType, ChangeType, PlanStatus, Quarter

        with translation.override("en"):
            self.assertEqual(str(PlanStatus.DRAFT.label), "Draft")
            self.assertEqual(str(PlanStatus.INTERNALLY_APPROVED.label), "Internally approved")
            self.assertEqual(str(PlanStatus.EFFECTIVE.label), "Effective")
            self.assertEqual(str(PlanStatus.ARCHIVED.label), "Archived")
            self.assertEqual(str(Quarter.Q1.label), "First quarter")
            self.assertEqual(str(AuditType.FINANCIAL.label), "Financial")
            self.assertEqual(str(AuditMethod.FIELD_VISIT.label), "Field visit")
            self.assertEqual(str(ChangeType.PRIORITY_REORDER.label), "Priority reorder")
            plan_form = AnnualPlanForm()
            self.assertEqual(str(plan_form.fields["title_ar"].label), "Plan title in Arabic")
            reset = gettext("لإعادة ضبط كلمة المرور استخدم الرابط التالي مرة واحدة خلال %(minutes)s دقيقة:\n%(link)s")
            self.assertEqual(
                reset,
                "To reset your password use the following link once within %(minutes)s minutes:\n%(link)s",
            )
        with translation.override("ar"):
            self.assertEqual(str(PlanStatus.DRAFT.label), "مسودة")

    def test_workpapers_module_translates_in_english(self):
        from django.utils.translation import gettext

        from apps.workpapers.models import Status

        with translation.override("en"):
            self.assertEqual(str(Status.DRAFT.label), "Draft")
            self.assertEqual(str(Status.SUBMITTED_FOR_REVIEW.label), "Submitted for review")
            self.assertEqual(str(Status.REVIEWED.label), "Reviewed")
            self.assertEqual(str(Status.RETURNED_FOR_REVISION.label), "Returned for revision")
            self.assertEqual(gettext("أوراق العمل"), "Workpapers")
            self.assertEqual(gettext("ورقة العمل"), "Workpaper")
            self.assertEqual(gettext("ورقة عمل جديدة"), "New workpaper")
            self.assertEqual(gettext("تقديم للمراجعة"), "Submit for review")
            self.assertEqual(gettext("اعتماد ورقة العمل"), "Approve workpaper")
            self.assertEqual(gettext("إعادة للتعديل"), "Return for revision")
            self.assertEqual(gettext("استئناف التعديل"), "Resume editing")
            self.assertEqual(gettext("رفع الدليل"), "Upload evidence")
            self.assertEqual(gettext("تنزيل"), "Download")
            self.assertEqual(gettext("عدد الأدلة"), "Evidence count")
        with translation.override("ar"):
            self.assertEqual(str(Status.DRAFT.label), "مسودة")

    def test_engagement_workpapers_tab_renders_in_english(self):
        from apps.accounts.management.commands.seed_roles import Command as SeedRoles
        from apps.engagements.models import Engagement, EngagementMember, WorkProgram, WorkProgramProcedure, next_sequence
        from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
        from apps.universe.models import AuditableEntity
        from apps.workpapers.models import Workpaper

        SeedRoles().handle()
        head = make_user("i18n_head", "head")
        auditor = make_user("i18n_auditor", "auditor")
        supervisor = make_user("i18n_super", "supervisor")
        entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=reference,
            planned_hours=120,
            created_by=head,
            updated_by=head,
        )
        engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة تدقيق حوكمة تقنية المعلومات",
            linked_entity=entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=supervisor,
            created_by=head,
            updated_by=head,
        )
        EngagementMember.objects.create(engagement=engagement, user=auditor)
        EngagementMember.objects.create(engagement=engagement, user=head)
        program = WorkProgram.objects.create(engagement=engagement, created_by=supervisor)
        procedure = WorkProgramProcedure.objects.create(
            work_program=program,
            sequence=1,
            description="مراجعة مصفوفة الصلاحيات",
        )
        WorkProgramProcedure.objects.create(
            work_program=program,
            sequence=2,
            description="فحص سجلات الدخول",
        )
        Workpaper.objects.create(
            procedure=procedure,
            title_ar="اختبار عناصر التحكم في الوصول",
            title_en="Access control testing",
            prepared_by=auditor,
            created_by=auditor,
        )
        enable_mfa(head)
        self.client.post("/en/login/", {"username": "i18n_head", "password": TEST_PASSWORD})
        self.client.post("/en/login/totp/", {"code": totp_now(head)})
        response = self.client.get(f"/en/engagements/{engagement.pk}/?tab=workpapers")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'dir="ltr"')
        self.assertContains(response, 'lang="en"')
        self.assertContains(response, "Workpapers")
        self.assertContains(response, "New workpaper")
        self.assertNotContains(response, "أوراق العمل")

    def test_findings_module_translates_in_english(self):
        from django.utils.translation import gettext

        from apps.findings.models import FindingType
        from apps.findings.models import Impact
        from apps.findings.models import Likelihood
        from apps.findings.models import RiskCategory
        from apps.findings.models import Severity
        from apps.findings.models import Source
        from apps.findings.models import Status

        with translation.override("en"):
            self.assertEqual(str(Status.DRAFT.label), "Draft")
            self.assertEqual(str(Status.APPROVED.label), "Approved")
            self.assertEqual(str(FindingType.DESIGN_DEFICIENCY.label), "Control design deficiency")
            self.assertEqual(str(FindingType.OPERATING_DEFICIENCY.label), "Control operation deficiency")
            self.assertEqual(str(Likelihood.LIKELY.label), "Likely")
            self.assertEqual(str(Impact.SEVERE.label), "Severe")
            self.assertEqual(str(Severity.CRITICAL.label), "Critical")
            self.assertEqual(str(Severity.VERY_LOW.label), "Very low")
            self.assertEqual(str(Source.INTERNAL_AUDIT.label), "Internal audit")
            self.assertEqual(str(Source.REGULATORY_REPORT.label), "Regulatory body report")
            self.assertEqual(str(RiskCategory.AML_CTF.label), "Anti-money laundering and counter-terrorist financing")
            self.assertEqual(gettext("الملاحظات"), "Findings")
            self.assertEqual(gettext("لا ملاحظات بعد."), "No findings yet.")
            self.assertEqual(gettext("ملاحظة جديدة"), "New finding")
            self.assertEqual(gettext("درجة الخطورة"), "Risk severity")
            self.assertEqual(gettext("عدد التوصيات"), "Recommendations count")
            self.assertEqual(gettext("تجاوز حد التحمّل"), "Tolerance breach")
            self.assertEqual(gettext("الحجز الرقابي"), "Regulatory hold")
            self.assertEqual(gettext("إنشاء الملاحظة"), "Create finding")
        with translation.override("ar"):
            self.assertEqual(str(Status.DRAFT.label), "مسودة")
            self.assertEqual(gettext("الملاحظات"), "الملاحظات")

    def test_engagement_findings_tab_renders_in_english(self):
        from apps.accounts.management.commands.seed_roles import Command as SeedRoles
        from apps.engagements.models import Engagement, EngagementMember, next_sequence
        from apps.findings.models import Finding, Impact, Likelihood, Recommendation, RiskCategory, RootCauseCategory, Source
        from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
        from apps.universe.models import AuditableEntity

        SeedRoles().handle()
        head = make_user("i18n_findings_head", "head")
        auditor = make_user("i18n_findings_auditor", "auditor")
        supervisor = make_user("i18n_findings_super", "supervisor")
        entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=reference,
            planned_hours=120,
            created_by=head,
            updated_by=head,
        )
        engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة تدقيق حوكمة تقنية المعلومات",
            linked_entity=entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=supervisor,
            created_by=head,
            updated_by=head,
        )
        EngagementMember.objects.create(engagement=engagement, user=auditor)
        finding = Finding.objects.create(
            engagement=engagement,
            title_ar="غياب مصفوفة صلاحيات مُحدَّثة",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُحدَّث المصفوفة منذ عامين.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="وصول غير مصرَّح به إلى الأنظمة الحساسة.",
            statement="لا توجد مصفوفة صلاحيات معتمدة ومُحدَّثة.",
            recommendation_summary="تحديث المصفوفة واعتمادها سنوياً.",
            prepared_by=auditor,
        )
        Recommendation.objects.create(finding=finding, title_ar="تحديث المصفوفة", text_ar="يوصى بتحديث المصفوفة سنوياً.")
        enable_mfa(head)
        self.client.post("/en/login/", {"username": "i18n_findings_head", "password": TEST_PASSWORD})
        self.client.post("/en/login/totp/", {"code": totp_now(head)})
        response = self.client.get(f"/en/engagements/{engagement.pk}/?tab=findings")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'dir="ltr"')
        self.assertContains(response, 'lang="en"')
        self.assertContains(response, "Findings")
        self.assertContains(response, "New finding")
        self.assertContains(response, "Risk severity")
        self.assertContains(response, "Recommendations count")
        self.assertContains(response, "Prepared by")
        self.assertNotContains(response, "الملاحظات")
        self.assertNotContains(response, "درجة الخطورة")

    def test_responses_module_translates_in_english(self):
        from django.utils.translation import gettext

        from apps.findings.models import Status
        from apps.responses.models import ReviewDecision, Stance

        with translation.override("en"):
            self.assertEqual(str(Status.SENT_TO_AUDITEE.label), "Sent to auditee")
            self.assertEqual(str(Status.AWAITING_RESPONSE.label), "Awaiting response")
            self.assertEqual(str(Status.RESPONDED.label), "Responded (under auditor review)")
            self.assertEqual(str(Status.IN_TREATMENT.label), "In treatment")
            self.assertEqual(str(Status.CLOSED.label), "Closed")
            self.assertEqual(str(Stance.AGREE.label), "Agree")
            self.assertEqual(str(Stance.OBJECT.label), "Object")
            self.assertEqual(str(ReviewDecision.ACCEPTED.label), "Accept response")
            self.assertEqual(str(ReviewDecision.CLARIFICATION_REQUESTED.label), "Request clarification")
            self.assertEqual(str(ReviewDecision.OBJECTION_KEPT.label), "Keep finding with recorded objection")
            self.assertEqual(gettext("ملاحظات جهتي"), "My findings")
            self.assertEqual(gettext("إلغاء الرد"), "Cancel response")
            self.assertEqual(gettext("بانتظار مراجعة المدقق"), "Awaiting auditor review")
            self.assertEqual(gettext("ردود الإدارة"), "Management responses")
            self.assertEqual(gettext("مهلة الرد"), "Response deadline")
            self.assertEqual(gettext("بانتظار الرد"), "Awaiting response")
        with translation.override("ar"):
            self.assertEqual(str(Status.AWAITING_RESPONSE.label), "بانتظار الرد")
            self.assertEqual(gettext("ملاحظات جهتي"), "ملاحظات جهتي")

    def test_auditee_response_pages_render_in_english(self):
        from datetime import timedelta

        from django.urls import reverse
        from django.utils import timezone

        from apps.accounts.management.commands.seed_roles import Command as SeedRoles
        from apps.engagements.models import Engagement, EngagementMember, next_sequence
        from apps.findings.models import Finding, Impact, Likelihood, Recommendation, RiskCategory, RootCauseCategory, Source, Status
        from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
        from apps.universe.models import AuditableEntity

        SeedRoles().handle()
        head = make_user("i18n_resp_head", "head")
        supervisor = make_user("i18n_resp_super", "supervisor")
        auditor = make_user("i18n_resp_auditor", "auditor")
        entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        make_user("i18n_resp_auditee", "auditee", entity=entity)
        reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=reference,
            planned_hours=120,
            created_by=head,
            updated_by=head,
        )
        engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة تدقيق حوكمة تقنية المعلومات",
            linked_entity=entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=supervisor,
            created_by=head,
            updated_by=head,
        )
        EngagementMember.objects.create(engagement=engagement, user=auditor)
        finding = Finding.objects.create(
            engagement=engagement,
            title_ar="غياب مصفوفة صلاحيات مُحدَثة",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُحدَث المصفوفة منذ عامين.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="وصول غير مُصرَّح به إلى الأنظمة الحساسة.",
            statement="لا توجد مصفوفة صلاحيات معتمدة ومُحدَثة.",
            recommendation_summary="تحديث المصفوفة واعتمادها سنوياً.",
            prepared_by=auditor,
        )
        Recommendation.objects.create(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يُوصى بتحديث مصفوفة الصلاحيات واعتمادها سنوياً.",
        )
        finding.submitted_at = timezone.now()
        finding.submitted_by = supervisor
        finding.status = Status.APPROVED
        finding.approved_by = supervisor
        finding.save()
        finding.status = Status.SENT_TO_AUDITEE
        finding.sent_to_auditee_at = timezone.now()
        finding.response_deadline = timezone.now() + timedelta(days=3)
        finding.save()
        from apps.accounts.models import User

        auditee = User.objects.get(username="i18n_resp_auditee")
        enable_mfa(auditee)
        self.client.post("/en/login/", {"username": "i18n_resp_auditee", "password": TEST_PASSWORD})
        self.client.post("/en/login/totp/", {"code": totp_now(auditee)})
        response = self.client.get("/en/responses/my/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'dir="ltr"')
        self.assertContains(response, 'lang="en"')
        self.assertContains(response, "My findings")
        self.assertContains(response, "Sent to auditee")
        self.assertContains(response, "Response deadline")
        self.assertContains(response, "Response status")
        self.assertNotContains(response, "ملاحظات جهتي")
        self.assertNotContains(response, "مهلة الرد")
        with translation.override("en"):
            window_url = reverse("responses:response_window_open", args=[finding.pk])
            detail_url = reverse("responses:auditee_finding_detail", args=[finding.pk])
        self.client.post(window_url)
        detail = self.client.get(detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'dir="ltr"')
        self.assertContains(detail, 'lang="en"')
        self.assertContains(detail, "Management responses")
        self.assertContains(detail, "Awaiting response")
        self.assertContains(detail, "Submit management response")
        self.assertContains(detail, "Submit response as a numbered version")
        self.assertNotContains(detail, "ردود الإدارة")
        self.assertNotContains(detail, "تقديم رد الإدارة")

    def test_thread_language_resets_after_english_request(self):
        from django.urls import reverse

        self.client.get("/en/login/")
        self.assertEqual(translation.get_language(), settings.LANGUAGE_CODE)
        self.assertEqual(reverse("accounts:login"), "/login/")
        self.assertEqual(reverse("core:dashboard"), "/")

    def test_thread_language_resets_when_session_policy_short_circuits(self):
        from django.urls import reverse

        from apps.accounts.models import User
        from apps.accounts.models import UserSession

        make_user("locale_orphan_user")
        user = User.objects.get(username="locale_orphan_user")
        enable_mfa(user)
        self.client.post("/en/login/", {"username": "locale_orphan_user", "password": TEST_PASSWORD})
        self.client.post("/en/login/totp/", {"code": totp_now(user)})
        UserSession.objects.filter(user=user).delete()
        response = self.client.get("/en/profile/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(translation.get_language(), settings.LANGUAGE_CODE)
        self.assertEqual(reverse("accounts:login"), "/login/")

    def test_english_route_without_trailing_slash_redirects_in_english(self):
        response = self.client.get("/en/login")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.headers["Location"], "/en/login/")
        self.assertEqual(translation.get_language(), settings.LANGUAGE_CODE)

    def test_locale_reset_middleware_resets_language_when_view_raises(self):
        from django.test import RequestFactory

        from apps.accounts.middleware import LocaleResetMiddleware

        translation.activate("en")
        try:

            def failing_view(request):
                raise RuntimeError("boom")

            with self.assertRaises(RuntimeError):
                LocaleResetMiddleware(failing_view)(RequestFactory().get("/"))
            self.assertEqual(translation.get_language(), settings.LANGUAGE_CODE)
        finally:
            translation.deactivate()

    def test_english_response_keeps_content_language_header(self):
        response = self.client.get("/en/login/")
        self.assertEqual(response.headers["Content-Language"], "en")
        self.assertEqual(translation.get_language(), settings.LANGUAGE_CODE)
