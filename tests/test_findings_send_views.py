from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import next_sequence
from apps.findings.models import Finding, RootCauseCategory
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import Recommendation
from apps.findings.models import RiskCategory
from apps.findings.models import Source
from apps.findings.models import Status
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.settings_i18n.services import add_working_days
from apps.universe.models import AuditableEntity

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


class FindingSendViewSetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.entity = AuditableEntity.objects.create(
            name_ar="قسم تقنية المعلومات", entity_type="department"
        )
        # الإرسال يتطلب عميل تدقيق نشطاً للجهة (ن-19).
        make_user("entity_auditee", "auditee", entity=self.entity)
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(
            year=2026, title_ar="الخطة السنوية", created_by=self.head
        )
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
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)

    def create_approved_finding(self):
        finding = Finding.objects.create(
            engagement=self.engagement,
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
            prepared_by=self.auditor,
        )
        Recommendation.objects.create(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يُوصى بتحديث مصفوفة الصلاحيات واعتمادها سنوياً.",
        )
        finding.submitted_at = timezone.now()
        finding.submitted_by = finding.prepared_by
        finding.status = Status.APPROVED
        finding.approved_by = self.supervisor
        finding.save()
        return finding


class FindingSendToAuditeeViewTests(FindingSendViewSetup):
    def test_supervisor_send_approved_finding_success(self):
        finding = self.create_approved_finding()
        _login(self.client, "planner")
        response = self.client.post(
            reverse("findings:finding_send_to_auditee", args=[finding.pk])
        )
        self.assertRedirects(
            response, reverse("findings:finding_detail", args=[finding.pk])
        )
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.SENT_TO_AUDITEE)
        self.assertIsNotNone(finding.sent_to_auditee_at)
        self.assertIsNotNone(finding.response_deadline)
        expected_date = add_working_days(timezone.localdate(), 3)
        self.assertEqual(timezone.localdate(finding.response_deadline), expected_date)
        self.assertEqual(finding.response_deadline_reason, "")

    def test_head_send_approved_finding_success(self):
        finding = self.create_approved_finding()
        _login(self.client, "chief")
        response = self.client.post(
            reverse("findings:finding_send_to_auditee", args=[finding.pk])
        )
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.SENT_TO_AUDITEE)

    def test_auditor_send_forbidden(self):
        finding = self.create_approved_finding()
        _login(self.client, "auditor1")
        response = self.client.post(
            reverse("findings:finding_send_to_auditee", args=[finding.pk])
        )
        self.assertEqual(response.status_code, 403)
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.APPROVED)

    def test_send_non_approved_finding_rejected(self):
        finding = Finding.objects.create(
            engagement=self.engagement,
            title_ar="غياب مصفوفة صلاحيات مُحدَثة",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُحدَث المصفوفة منذ عامين.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="وصول غير مُصرّح به إلى الأنظمة الحساسة.",
            statement="لا توجد مصفوفة صلاحيات معتمدة ومُحدَثة.",
            recommendation_summary="تحديث المصفوفة واعتمادها سنوياً.",
            prepared_by=self.auditor,
        )
        _login(self.client, "planner")
        response = self.client.post(
            reverse("findings:finding_send_to_auditee", args=[finding.pk])
        )
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.DRAFT)

    def test_custom_deadline_without_reason_rejected(self):
        finding = self.create_approved_finding()
        _login(self.client, "planner")
        response = self.client.post(
            reverse("findings:finding_send_to_auditee", args=[finding.pk]),
            {"deadline_days": 5},
        )
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.APPROVED)
        self.assertIsNone(finding.response_deadline)

    def test_custom_deadline_with_reason_success(self):
        finding = self.create_approved_finding()
        _login(self.client, "planner")
        response = self.client.post(
            reverse("findings:finding_send_to_auditee", args=[finding.pk]),
            {"deadline_days": 5, "deadline_reason": "طلب إجراءات تصحيحية ممتدة."},
        )
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.SENT_TO_AUDITEE)
        expected_date = add_working_days(timezone.localdate(), 5)
        self.assertEqual(timezone.localdate(finding.response_deadline), expected_date)
        self.assertEqual(finding.response_deadline_reason, "طلب إجراءات تصحيحية ممتدة.")

    def test_send_records_audit_event(self):
        finding = self.create_approved_finding()
        _login(self.client, "planner")
        self.client.post(reverse("findings:finding_send_to_auditee", args=[finding.pk]))
        self.assertInAuditLog("finding_sent_to_auditee", username="planner")


class FindingExtendDeadlineViewTests(FindingSendViewSetup):
    def _send(self, finding, status_after=Status.SENT_TO_AUDITEE):
        finding.status = Status.SENT_TO_AUDITEE
        finding.sent_to_auditee_at = timezone.now()
        finding.response_deadline = timezone.now() + timedelta(days=3)
        finding.save()
        if status_after == Status.AWAITING_RESPONSE:
            finding.status = Status.AWAITING_RESPONSE
            finding.save()
        return finding

    def test_supervisor_extend_on_sent_finding_success(self):
        finding = self._send(self.create_approved_finding())
        _login(self.client, "planner")
        response = self.client.post(
            reverse("findings:finding_extend_deadline", args=[finding.pk]),
            {"deadline_days": 7, "reason": "حاجة لوقت إضافي لإعداد الرد."},
        )
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        expected_date = add_working_days(timezone.localdate(), 7)
        self.assertEqual(timezone.localdate(finding.response_deadline), expected_date)
        self.assertEqual(finding.response_deadline_reason, "حاجة لوقت إضافي لإعداد الرد.")
        self.assertEqual(finding.status, Status.SENT_TO_AUDITEE)
        self.assertInAuditLog("response_deadline_extended", username="planner")

    def test_supervisor_extend_on_awaiting_response_success(self):
        finding = self._send(
            self.create_approved_finding(), status_after=Status.AWAITING_RESPONSE
        )
        _login(self.client, "planner")
        response = self.client.post(
            reverse("findings:finding_extend_deadline", args=[finding.pk]),
            {"deadline_days": 10, "reason": "طُلب بيانات إضافية من العميل."},
        )
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.AWAITING_RESPONSE)
        self.assertEqual(finding.response_deadline_reason, "طُلب بيانات إضافية من العميل.")

    def test_auditor_extend_forbidden(self):
        finding = self._send(self.create_approved_finding())
        old_deadline = finding.response_deadline
        _login(self.client, "auditor1")
        response = self.client.post(
            reverse("findings:finding_extend_deadline", args=[finding.pk]),
            {"deadline_days": 7, "reason": "محاولة غير مصرح بها."},
        )
        self.assertEqual(response.status_code, 403)
        finding.refresh_from_db()
        self.assertEqual(finding.response_deadline, old_deadline)

    def test_extend_without_reason_rejected(self):
        finding = self._send(self.create_approved_finding())
        old_deadline = finding.response_deadline
        _login(self.client, "planner")
        response = self.client.post(
            reverse("findings:finding_extend_deadline", args=[finding.pk]),
            {"deadline_days": 7},
        )
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        self.assertEqual(finding.response_deadline, old_deadline)

    def test_extend_on_approved_finding_rejected(self):
        finding = self.create_approved_finding()
        _login(self.client, "planner")
        response = self.client.post(
            reverse("findings:finding_extend_deadline", args=[finding.pk]),
            {"deadline_days": 7, "reason": "غير منطبق على الملاحظة المعتمدة."},
        )
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        self.assertIsNone(finding.response_deadline)


class FindingDetailSendUITests(FindingSendViewSetup):
    def test_detail_shows_send_form_for_supervisor_on_approved(self):
        finding = self.create_approved_finding()
        _login(self.client, "planner")
        response = self.client.get(reverse("findings:finding_detail", args=[finding.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "إرسال رسمي لعميل التدقيق")

    def test_detail_shows_extend_form_on_sent_to_auditee(self):
        finding = self.create_approved_finding()
        finding.status = Status.SENT_TO_AUDITEE
        finding.sent_to_auditee_at = timezone.now()
        finding.response_deadline = timezone.now() + timedelta(days=3)
        finding.save()
        _login(self.client, "planner")
        response = self.client.get(reverse("findings:finding_detail", args=[finding.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "تمديد مهلة الرد")

    def test_detail_hides_send_form_for_auditor(self):
        finding = self.create_approved_finding()
        _login(self.client, "auditor1")
        response = self.client.get(reverse("findings:finding_detail", args=[finding.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "إرسال رسمي لعميل التدقيق")
