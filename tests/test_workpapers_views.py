from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.engagements.models import next_sequence
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.universe.models import AuditableEntity
from apps.workpapers.models import Status
from apps.workpapers.models import Workpaper

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class WorkpaperViewTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.other_supervisor = make_user("planner2", "supervisor", division="it_payment_systems")
        self.auditor = make_user("auditor1", "auditor")
        self.auditor2 = make_user("auditor2", "auditor")
        self.auditor3 = make_user("auditor3", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.sysadmin = make_user("sysadmin1", "sysadmin")
        self.auditee = make_user("auditee1", "auditee")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            planned_hours=120,
            created_by=self.head,
            updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة تدقيق حوكمة تقنية المعلومات",
            linked_entity=self.entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor2)
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        self.procedure = WorkProgramProcedure.objects.create(
            work_program=program,
            sequence=1,
            description="مراجعة مصفوفة الصلاحيات",
        )

    def _create_data(self, **extra):
        data = {
            "title_ar": "اختبار عناصر التحكم في الوصول",
            "title_en": "Access control testing",
            "description": "أوراق إثبات مراجعة الصلاحيات",
        }
        data.update(extra)
        return data

    def _create_workpaper(self, username="auditor1"):
        _login(self.client, username)
        return self.client.post(reverse("workpapers:workpaper_create", args=[self.procedure.pk]), self._create_data())

    def _submitted_workpaper(self):
        self._create_workpaper()
        workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")
        self.client.post(reverse("workpapers:workpaper_submit", args=[workpaper.pk]))
        workpaper.refresh_from_db()
        return workpaper

    def test_member_creates_draft_with_audit_log(self):
        response = self._create_workpaper()
        self.assertEqual(response.status_code, 302)
        workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")
        self.assertEqual(workpaper.status, Status.DRAFT)
        self.assertEqual(workpaper.prepared_by, self.auditor)
        self.assertEqual(workpaper.procedure, self.procedure)
        self.assertInAuditLog("workpaper_created", username="auditor1")

    def test_create_requires_team_membership(self):
        self._create_workpaper("auditor3")
        self.assertFalse(Workpaper.objects.exists())

    def test_create_requires_workpaper_execute_permission(self):
        _login(self.client, "watcher")
        response = self.client.post(reverse("workpapers:workpaper_create", args=[self.procedure.pk]), self._create_data())
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Workpaper.objects.exists())

    def test_create_refused_for_terminal_engagement(self):
        Engagement.objects.filter(pk=self.engagement.pk).update(status="cancelled")
        self._create_workpaper()
        self.assertFalse(Workpaper.objects.exists())

    def test_create_form_requires_arabic_title(self):
        _login(self.client, "auditor1")
        response = self.client.post(reverse("workpapers:workpaper_create", args=[self.procedure.pk]), self._create_data(title_ar="   "))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Workpaper.objects.exists())

    def test_preparer_edits_draft(self):
        self._create_workpaper()
        workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")
        response = self.client.post(
            reverse("workpapers:workpaper_edit", args=[workpaper.pk]),
            self._create_data(title_ar="عنوان معدَّل"),
        )
        self.assertEqual(response.status_code, 302)
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.title_ar, "عنوان معدَّل")
        self.assertInAuditLog("workpaper_updated", username="auditor1")

    def test_edit_only_by_preparer(self):
        self._create_workpaper()
        workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")
        _login(self.client, "auditor2")
        self.client.post(reverse("workpapers:workpaper_edit", args=[workpaper.pk]), self._create_data(title_ar="عنوان مغتصب"))
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.title_ar, "اختبار عناصر التحكم في الوصول")

    def test_edit_only_in_draft(self):
        workpaper = self._submitted_workpaper()
        _login(self.client, "auditor1")
        self.client.post(reverse("workpapers:workpaper_edit", args=[workpaper.pk]), self._create_data(title_ar="عنوان متأخر"))
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.title_ar, "اختبار عناصر التحكم في الوصول")

    def test_submit_only_by_preparer(self):
        self._create_workpaper()
        workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")
        _login(self.client, "chief")
        self.client.post(reverse("workpapers:workpaper_submit", args=[workpaper.pk]))
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.status, Status.DRAFT)

    def test_head_reviews_submitted_workpaper(self):
        workpaper = self._submitted_workpaper()
        _login(self.client, "chief")
        response = self.client.post(reverse("workpapers:workpaper_review", args=[workpaper.pk]), {"review_notes": "استيفاء كامل"})
        self.assertEqual(response.status_code, 302)
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.status, Status.REVIEWED)
        self.assertEqual(workpaper.reviewed_by, self.head)
        self.assertIsNotNone(workpaper.reviewed_at)
        self.assertEqual(workpaper.review_notes, "استيفاء كامل")
        self.assertInAuditLog("workpaper_reviewed", username="chief")

    def test_preparer_cannot_review_own_workpaper(self):
        _login(self.client, "planner")
        self.client.post(reverse("workpapers:workpaper_create", args=[self.procedure.pk]), self._create_data())
        workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")
        self.client.post(reverse("workpapers:workpaper_submit", args=[workpaper.pk]))
        self.client.post(reverse("workpapers:workpaper_review", args=[workpaper.pk]), {"review_notes": ""})
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.status, Status.SUBMITTED_FOR_REVIEW)

    def test_review_requires_review_permission(self):
        workpaper = self._submitted_workpaper()
        _login(self.client, "auditor1")
        response = self.client.post(reverse("workpapers:workpaper_review", args=[workpaper.pk]), {"review_notes": ""})
        self.assertEqual(response.status_code, 403)
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.status, Status.SUBMITTED_FOR_REVIEW)

    def test_out_of_division_supervisor_cannot_see_or_review(self):
        workpaper = self._submitted_workpaper()
        _login(self.client, "planner2")
        detail = self.client.get(reverse("workpapers:workpaper_detail", args=[workpaper.pk]))
        self.assertEqual(detail.status_code, 404)
        review = self.client.post(reverse("workpapers:workpaper_review", args=[workpaper.pk]), {"review_notes": ""})
        self.assertEqual(review.status_code, 404)
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.status, Status.SUBMITTED_FOR_REVIEW)

    def test_return_requires_reason(self):
        workpaper = self._submitted_workpaper()
        _login(self.client, "chief")
        self.client.post(reverse("workpapers:workpaper_return", args=[workpaper.pk]), {"return_reason": ""})
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.status, Status.SUBMITTED_FOR_REVIEW)
        self.client.post(reverse("workpapers:workpaper_return", args=[workpaper.pk]), {"return_reason": "بيانات الإثبات ناقصة"})
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.status, Status.RETURNED_FOR_REVISION)
        self.assertEqual(workpaper.return_reason, "بيانات الإثبات ناقصة")
        self.assertInAuditLog("workpaper_returned", username="chief")

    def test_return_from_reviewed_status(self):
        workpaper = self._submitted_workpaper()
        _login(self.client, "chief")
        self.client.post(reverse("workpapers:workpaper_review", args=[workpaper.pk]), {"review_notes": ""})
        self.client.post(reverse("workpapers:workpaper_return", args=[workpaper.pk]), {"return_reason": "ملاحظة لاحقة على الاعتماد"})
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.status, Status.RETURNED_FOR_REVISION)

    def test_resume_by_preparer_only(self):
        workpaper = self._submitted_workpaper()
        _login(self.client, "chief")
        self.client.post(reverse("workpapers:workpaper_return", args=[workpaper.pk]), {"return_reason": "إعادة للاختبار"})
        _login(self.client, "auditor2")
        self.client.post(reverse("workpapers:workpaper_resume", args=[workpaper.pk]))
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.status, Status.RETURNED_FOR_REVISION)
        _login(self.client, "auditor1")
        self.client.post(reverse("workpapers:workpaper_resume", args=[workpaper.pk]))
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.status, Status.DRAFT)

    def test_archive_draft_by_preparer_only(self):
        self._create_workpaper()
        workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")
        _login(self.client, "auditor2")
        self.client.post(reverse("workpapers:workpaper_archive", args=[workpaper.pk]))
        workpaper.refresh_from_db()
        self.assertFalse(workpaper.is_deleted)
        _login(self.client, "auditor1")
        self.client.post(reverse("workpapers:workpaper_archive", args=[workpaper.pk]))
        workpaper.refresh_from_db()
        self.assertTrue(workpaper.is_deleted)
        self.assertInAuditLog("workpaper_archived", username="auditor1")
        response = self.client.get(reverse("workpapers:workpaper_detail", args=[workpaper.pk]))
        self.assertEqual(response.status_code, 404)

    def test_visibility_auditor_non_member_gets_404(self):
        self._create_workpaper()
        workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")
        _login(self.client, "auditor3")
        response = self.client.get(reverse("workpapers:workpaper_detail", args=[workpaper.pk]))
        self.assertEqual(response.status_code, 404)

    def test_visibility_head_sees_all(self):
        self._create_workpaper()
        workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")
        _login(self.client, "chief")
        response = self.client.get(reverse("workpapers:workpaper_detail", args=[workpaper.pk]))
        self.assertEqual(response.status_code, 200)

    def test_visibility_division_supervisor_sees(self):
        self._create_workpaper()
        workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")
        self.other_supervisor.division = "financial_audit"
        self.other_supervisor.save()
        _login(self.client, "planner2")
        response = self.client.get(reverse("workpapers:workpaper_detail", args=[workpaper.pk]))
        self.assertEqual(response.status_code, 200)

    def test_no_access_for_viewer_sysadmin_auditee(self):
        self._create_workpaper()
        workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")
        for username in ("watcher", "sysadmin1", "auditee1"):
            _login(self.client, username)
            response = self.client.get(reverse("workpapers:workpaper_detail", args=[workpaper.pk]))
            self.assertIn(response.status_code, {403, 404})
