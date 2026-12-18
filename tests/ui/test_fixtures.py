"""اختبار باني البيانات الاختبارية للواجهة (tests/ui/fixtures.py).

يُثبت أن الباني يعمل حتمياً، وأنه يغطي الأدوار الستة بـMFA، وكل الحالات التي تحتاجها مصفوفة التغطية
(حالات المهام والملاحظات وأوراق العمل)، وأنه لا يحوي بيانات حقيقية.
"""
from django.test import override_settings

from tests.base import BaseUserTestCase
from tests.ui.fixtures import DEMO_PASSWORD, build_demo_dataset

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])  # للسرعة في الاختبارات فقط


@FAST_HASHER
class DemoDatasetTests(BaseUserTestCase):
    @classmethod
    def setUpTestData(cls):
        cls.d = build_demo_dataset()  # مرة واحدة للصنف: البناء مكلف

    def test_roles_users_and_mfa(self):
        d = self.d
        roles = {u.role.code for u in d.users.values()}
        self.assertEqual(roles, {"head", "supervisor", "auditor", "viewer", "sysadmin", "auditee"})
        for user in d.users.values():
            self.assertTrue(user.mfa_enabled, user.username)
            self.assertTrue(user.check_password(DEMO_PASSWORD))
        self.assertEqual(set(d.mfa_secrets), set(d.users))

    def test_states_needed_by_the_coverage_matrix(self):
        from apps.engagements.models import Engagement
        from apps.findings.models import Finding
        from apps.tasks.models import Task
        from apps.workpapers.models import Workpaper

        d = self.d
        self.assertGreaterEqual(len(set(Engagement.objects.values_list("status", flat=True))), 5)
        self.assertGreaterEqual(len(set(Task.objects.values_list("status", flat=True))), 4)
        self.assertGreaterEqual(len(set(Finding.objects.values_list("status", flat=True))), 5)
        self.assertGreaterEqual(len(set(Workpaper.objects.values_list("status", flat=True))), 3)
        self.assertTrue(d.auditee_entity_findings, "عميل التدقيق يحتاج ملاحظات مرتبطة بجهته")

    def test_choices_are_deterministic_per_seed(self):
        from tests.ui.fixtures import finding_specs

        self.assertEqual(finding_specs(seed=3, count=20), finding_specs(seed=3, count=20))
        self.assertNotEqual(finding_specs(seed=3, count=20), finding_specs(seed=4, count=20))

    def test_names_are_generic_not_real(self):
        from apps.universe.models import AuditableEntity

        for name in AuditableEntity.objects.values_list("name_ar", flat=True):
            self.assertRegex(name, r"(قسم|فرع|مكتب|وكيل|مركز|نظام|بوابة|مزوّد)")


@FAST_HASHER
class DemoDatasetScaleTests(BaseUserTestCase):
    def test_scale_multiplies_list_sizes(self):
        from apps.findings.models import Finding

        build_demo_dataset(scale=3)
        self.assertGreaterEqual(Finding.objects.count(), 100)


@FAST_HASHER
class PlanEditFixtureTests(BaseUserTestCase):
    """plan_edit يحوّل أي خطة غير مسودة إلى التفاصيل؛ فتُفحص صفحة التعديل بخطة مسودة (ملاحظة مراجعة الـPR على `e33fcab`)."""

    def test_plan_edit_is_probed_with_a_draft_plan(self):
        from apps.planning.models import AnnualPlan, PlanStatus
        from tests.ui.matrix import matrix_plan

        d = build_demo_dataset()
        self.assertEqual(d.draft_plan.status, PlanStatus.DRAFT)
        self.assertNotEqual(d.draft_plan.pk, d.plan.pk)
        self.assertEqual(AnnualPlan.objects.get(pk=d.plan.pk).status, PlanStatus.EFFECTIVE)
        edit = [i for i in matrix_plan(d) if i.route_key == "planning:plan_edit"]
        self.assertEqual(len(edit), 1)
        self.assertIn(f"/{d.draft_plan.pk}/", edit[0].path)


@FAST_HASHER
class EditPagesAreReachableTests(BaseUserTestCase):
    """صفحة التعديل تُفحص حين تفتحها الـview فعلاً لدور من أدوار المصفوفة، لا حين تحوّلها إلى التفاصيل
    (ملاحظة مراجعة الـPR على `e33fcab`): مسودة كاتبها المستخدم نفسه في مهمة غير مغلقة."""

    EDIT_ROUTES = ("planning:plan_edit", "findings:finding_edit", "findings:recommendation_edit", "workpapers:workpaper_edit")

    def open_as(self, username, path):
        from django.conf import settings
        from django.contrib.auth import get_user_model
        from django.test import Client

        from apps.accounts.models import UserSession

        user = get_user_model().objects.get(username=username)
        client = Client()
        client.force_login(user)
        UserSession.objects.create(session_key=client.session.session_key, user=user, ip_address="127.0.0.1")
        return client.get(path)

    def test_each_edit_page_opens_for_some_role_without_redirect(self):
        from tests.ui.matrix import ROLE_ORDER, matrix_plan

        d = build_demo_dataset()
        pages = {i.route_key: i.path for i in matrix_plan(d) if i.route_key in self.EDIT_ROUTES}
        self.assertEqual(set(pages), set(self.EDIT_ROUTES))
        for route, path in pages.items():
            statuses = {role: self.open_as(role, path).status_code for role in ROLE_ORDER}
            self.assertIn(200, statuses.values(), f"{route}: لا دور يفتح صفحة التعديل ({statuses})")

    def test_preferences_is_not_a_page(self):
        """GET على التفضيلات يحوّل دائماً إلى الملف الشخصي؛ فهي نقطة نهاية لا صفحة."""
        from tests.ui.route_kinds import ROUTE_KINDS

        self.assertEqual(ROUTE_KINDS["notifications:preferences"], "data")
