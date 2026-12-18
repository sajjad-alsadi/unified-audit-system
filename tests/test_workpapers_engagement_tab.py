import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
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
from apps.workpapers.evidence import validate_upload
from apps.workpapers.models import EvidenceFile
from apps.workpapers.models import Status
from apps.workpapers.models import Workpaper

from tests.base import BaseUserTestCase
from tests.base import TEST_PASSWORD
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


class WorkpaperEngagementTabTests(BaseUserTestCase):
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

    def _login(self, client, username):
        client.logout()
        client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
        user = User.objects.get(username=username)
        if not user.mfa_enabled:
            enable_mfa(user)
        client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})

    def _detail(self, username):
        self._login(self.client, username)
        return self.client.get(reverse("engagements:engagement_detail", args=[self.engagement.pk]), {"tab": "workpapers"})

    def _draft(self, user=None):
        return Workpaper.objects.create(
            procedure=self.procedure,
            title_ar="اختبار عناصر التحكم في الوصول",
            title_en="Access control testing",
            prepared_by=user or self.auditor,
            created_by=user or self.auditor,
        )

    def _submitted(self):
        workpaper = self._draft()
        workpaper.status = Status.SUBMITTED_FOR_REVIEW
        workpaper.save()
        return workpaper

    def test_head_sees_summary_counts_and_paper_row(self):
        self._draft()
        response = self._detail("chief")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "أوراق العمل")
        self.assertContains(response, "مسودة: 1")
        self.assertContains(response, "اختبار عناصر التحكم في الوصول")
        self.assertContains(response, "مراجعة مصفوفة الصلاحيات")
        self.assertContains(response, "auditor1")

    def test_summary_counts_reflect_all_statuses(self):
        workpaper = self._draft()
        workpaper.status = Status.SUBMITTED_FOR_REVIEW
        workpaper.save()
        response = self._detail("chief")
        counts = {entry["status"]: entry["count"] for entry in response.context["workpaper_counts"]}
        self.assertEqual(
            counts,
            {
                "draft": 0,
                "submitted_for_review": 1,
                "reviewed": 0,
                "returned_for_revision": 0,
            },
        )

    def test_preparer_sees_transition_buttons_but_other_member_does_not(self):
        self._draft()
        response = self._detail("auditor1")
        self.assertContains(response, "تقديم للمراجعة")
        self.assertContains(response, "تعديل")
        self.assertContains(response, "إلغاء الورقة")
        other = self._detail("auditor2")
        self.assertNotContains(other, "تقديم للمراجعة")
        self.assertNotContains(other, "إلغاء الورقة")

    def test_reviewer_sees_review_and_return_buttons_only_when_submitted(self):
        self._submitted()
        response = self._detail("chief")
        self.assertContains(response, "اعتماد")
        self.assertContains(response, "إعادة للتعديل")
        preparer = self._detail("auditor1")
        self.assertNotContains(preparer, "اعتماد")
        self.assertNotContains(preparer, "إعادة للتعديل")
        draft = self._draft(self.auditor2)
        draft.status = Status.SUBMITTED_FOR_REVIEW
        draft.save()
        reviewer_view = self._detail("planner")
        self.assertEqual(reviewer_view.context["workpaper_rows"][0]["paper"].status, Status.SUBMITTED_FOR_REVIEW)
        self.assertContains(reviewer_view, "اعتماد")

    def test_returned_paper_shows_resume_button_to_preparer(self):
        workpaper = self._draft()
        workpaper.status = Status.SUBMITTED_FOR_REVIEW
        workpaper.save()
        workpaper.status = Status.RETURNED_FOR_REVISION
        workpaper.return_reason = "يحتاج أدلة إضافية"
        workpaper.save()
        response = self._detail("auditor1")
        self.assertContains(response, "استئناف التعديل")
        other = self._detail("auditor2")
        self.assertNotContains(other, "استئناف التعديل")

    @override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="wp-tab-"))
    def test_evidence_count_is_annotated_per_paper(self):
        workpaper = self._draft()
        uploaded = SimpleUploadedFile("evidence.txt", b"sample evidence", content_type="text/plain")
        fields = validate_upload(workpaper, uploaded, pan_attestation=True)
        EvidenceFile(
            workpaper=workpaper,
            file=uploaded,
            uploaded_by=self.auditor,
            pan_attestation=True,
            **fields,
        ).save()
        response = self._detail("chief")
        rows = response.context["workpaper_rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["paper"].evidence_count, 1)

    def test_create_button_visible_to_members_with_execute_permission_only(self):
        member = self._detail("auditor1")
        self.assertContains(member, "ورقة عمل جديدة")
        lead = self._detail("planner")
        self.assertContains(lead, "ورقة عمل جديدة")
        outsider = self._detail("auditor3")
        self.assertNotContains(outsider, "ورقة عمل جديدة")
        head_not_member = self._detail("chief")
        self.assertNotContains(head_not_member, "ورقة عمل جديدة")

    def test_create_button_hidden_for_terminal_engagement(self):
        Engagement.objects.filter(pk=self.engagement.pk).update(status="cancelled")
        response = self._detail("auditor1")
        self.assertNotContains(response, "ورقة عمل جديدة")

    def test_non_member_auditor_sees_empty_tab_without_papers(self):
        self._draft()
        response = self._detail("auditor3")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "اختبار عناصر التحكم في الوصول")
        rows = response.context["workpaper_rows"]
        self.assertEqual(rows[0]["paper"], None)

    def test_other_division_supervisor_sees_no_papers(self):
        self._draft()
        response = self._detail("planner2")
        self.assertNotContains(response, "اختبار عناصر التحكم في الوصول")

    def test_viewer_sees_no_workpapers_section(self):
        self._draft()
        response = self._detail("watcher")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "أوراق العمل")

    def test_sysadmin_and_auditee_get_403_on_engagement_detail(self):
        self._draft()
        for username in ("sysadmin1", "auditee1"):
            response = self._detail(username)
            self.assertEqual(response.status_code, 403, username)
