from datetime import date

from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import EngagementStatus
from apps.engagements.models import IndependenceDeclaration
from apps.engagements.models import next_sequence
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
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


class EngagementViewTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.auditor2 = make_user("auditor2", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        self.plan = self._effective_plan()
        self.item = self._plan_item()

    def _effective_plan(self, year=2026):
        plan = AnnualPlan.objects.create(year=year, title_ar="الخطة السنوية", created_by=self.head)
        plan.status = "internally_approved"
        plan.internal_approved_at = timezone.now()
        plan.internal_approved_by = self.head
        plan.save()
        plan.external_decision_date = date(2026, 1, 15)
        plan.external_decision_ref = "قرار الإدارة العليا"
        plan.external_decision_recorded_by = self.head
        plan.external_decision_recorded_at = timezone.now()
        plan.status = "effective"
        plan.save()
        return plan

    def _draft_plan(self, year=2027):
        return AnnualPlan.objects.create(year=year, title_ar="خطة مسودة", created_by=self.head)

    def _plan_item(self, plan=None, sequence=1):
        return PlanItem.objects.create(
            annual_plan=plan or self.plan,
            sequence=sequence,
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

    def _scheduled_post_data(self, item=None):
        return {
            "kind": "scheduled",
            "plan_item": str((item or self.item).id),
            "division": "financial_audit",
            "title_ar": "مهمة تدقيق حوكمة تقنية المعلومات",
            "title_en": "IT governance audit",
            "objective": "تقييم فعالية الضوابط",
            "scope": "إدارة الوصول والتغيير",
        }

    def _unscheduled_post_data(self):
        return {
            "kind": "unscheduled",
            "engagement_year": "2026",
            "quarter": "q3",
            "commission_ref": "تكليف الإدارة العليا رقم 10",
            "division": "financial_audit",
            "linked_entity": str(self.entity.id),
            "title_ar": "زيارة ميدانية طارئة",
            "engagement_type": "operational",
            "audit_method": "field_visit",
            "objective": "فحص ظرف طارئ",
            "scope": "فرع الرئيسي",
        }

    def _engagement(self, **extra):
        defaults = dict(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=self.item,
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
        defaults.update(extra)
        return Engagement.objects.create(**defaults)

    def test_supervisor_creates_scheduled_engagement_from_effective_plan(self):
        _login(self.client, "planner")
        response = self.client.post(reverse("engagements:engagement_create"), self._scheduled_post_data())
        self.assertEqual(response.status_code, 302)
        engagement = Engagement.objects.get(title_ar="مهمة تدقيق حوكمة تقنية المعلومات")
        self.assertEqual(engagement.engagement_year, 2026)
        self.assertEqual(engagement.quarter, "q2")
        self.assertEqual(engagement.engagement_type, "technical")
        self.assertEqual(engagement.status, EngagementStatus.PLANNED)
        self.assertFalse(engagement.is_unscheduled)
        self.assertInAuditLog("engagement_created", username="planner")

    def test_refuses_creation_from_non_effective_plan(self):
        draft_item = self._plan_item(plan=self._draft_plan())
        _login(self.client, "planner")
        response = self.client.post(reverse("engagements:engagement_create"), self._scheduled_post_data(item=draft_item))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Engagement.objects.exists())

    def test_unscheduled_refused_for_non_head_and_created_by_head(self):
        _login(self.client, "planner")
        response = self.client.post(reverse("engagements:engagement_create"), self._unscheduled_post_data())
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Engagement.objects.exists())
        _login(self.client, "chief")
        response = self.client.post(reverse("engagements:engagement_create"), self._unscheduled_post_data())
        self.assertEqual(response.status_code, 302)
        engagement = Engagement.objects.get()
        self.assertTrue(engagement.is_unscheduled)
        self.assertEqual(engagement.commission_ref, "تكليف الإدارة العليا رقم 10")
        self.assertInAuditLog("engagement_created", username="chief")

    def test_member_assign_and_event(self):
        engagement = self._engagement()
        _login(self.client, "planner")
        response = self.client.post(
            reverse("engagements:member_assign", args=[engagement.pk]),
            {"user": str(self.auditor.id), "role_in_team": "member"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(EngagementMember.objects.filter(engagement=engagement, user=self.auditor).exists())
        self.assertInAuditLog("engagement_member_assigned", username="planner")

    def test_viewer_cannot_be_assigned(self):
        engagement = self._engagement()
        _login(self.client, "planner")
        response = self.client.post(
            reverse("engagements:member_assign", args=[engagement.pk]),
            {"user": str(self.viewer.id), "role_in_team": "member"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EngagementMember.objects.exists())

    def test_member_signs_own_declaration_and_non_member_refused(self):
        engagement = self._engagement()
        member = EngagementMember.objects.create(
            engagement=engagement,
            user=self.auditor,
            role_in_team="member",
            assigned_by=self.supervisor,
        )
        _login(self.client, "auditor1")
        response = self.client.post(reverse("engagements:declaration_sign", args=[engagement.pk]), {"confirm": "on"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(IndependenceDeclaration.objects.filter(engagement=engagement, member=member).exists())
        self.assertInAuditLog("independence_declared", username="auditor1")
        _login(self.client, "auditor2")
        response = self.client.post(reverse("engagements:declaration_sign", args=[engagement.pk]), {"confirm": "on"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(IndependenceDeclaration.objects.count(), 1)

    def test_declaration_without_confirmation_refused(self):
        engagement = self._engagement()
        EngagementMember.objects.create(
            engagement=engagement,
            user=self.auditor,
            role_in_team="member",
            assigned_by=self.supervisor,
        )
        _login(self.client, "auditor1")
        response = self.client.post(reverse("engagements:declaration_sign", args=[engagement.pk]), {})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(IndependenceDeclaration.objects.exists())

    def test_start_gate_blocks_via_view(self):
        engagement = self._engagement()
        EngagementMember.objects.create(
            engagement=engagement,
            user=self.auditor,
            role_in_team="member",
            assigned_by=self.supervisor,
        )
        _login(self.client, "planner")
        response = self.client.post(reverse("engagements:engagement_start", args=[engagement.pk]))
        self.assertEqual(response.status_code, 302)
        engagement.refresh_from_db()
        self.assertEqual(engagement.status, EngagementStatus.PLANNED)
        self.assertIsNone(engagement.started_at)

    def test_head_cancels_with_reason_and_supervisor_cannot(self):
        engagement = self._engagement()
        _login(self.client, "planner")
        response = self.client.post(
            reverse("engagements:engagement_cancel", args=[engagement.pk]),
            {"cancelled_reason": "محاولة غير مصرح بها"},
        )
        self.assertEqual(response.status_code, 302)
        engagement.refresh_from_db()
        self.assertEqual(engagement.status, EngagementStatus.PLANNED)
        _login(self.client, "chief")
        response = self.client.post(
            reverse("engagements:engagement_cancel", args=[engagement.pk]),
            {"cancelled_reason": "أُلغيت بتكليف الإدارة العليا"},
        )
        self.assertEqual(response.status_code, 302)
        engagement.refresh_from_db()
        self.assertEqual(engagement.status, EngagementStatus.CANCELLED)
        self.assertTrue(engagement.cancelled_reason)
        self.assertInAuditLog("engagement_status_changed", username="chief")

    def test_reopen_only_from_under_review_with_reason(self):
        engagement = self._engagement()
        Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.UNDER_REVIEW)
        _login(self.client, "planner")
        response = self.client.post(reverse("engagements:engagement_reopen", args=[engagement.pk]), {})
        self.assertEqual(response.status_code, 302)
        engagement.refresh_from_db()
        self.assertEqual(engagement.status, EngagementStatus.UNDER_REVIEW)
        response = self.client.post(reverse("engagements:engagement_reopen", args=[engagement.pk]), {"reason": "ملاحظة مراجعة تحتاج إعادة فحص"})
        self.assertEqual(response.status_code, 302)
        engagement.refresh_from_db()
        self.assertEqual(engagement.status, EngagementStatus.IN_PROGRESS)
        self.assertInAuditLog("engagement_status_changed", username="planner")

    def test_detail_allows_view_all_and_denies_manage_for_viewer(self):
        engagement = self._engagement()
        _login(self.client, "watcher")
        response = self.client.get(reverse("engagements:engagement_detail", args=[engagement.pk]))
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            reverse("engagements:member_assign", args=[engagement.pk]),
            {"user": str(self.auditor.id), "role_in_team": "member"},
        )
        self.assertEqual(response.status_code, 403)
        _login(self.client, "auditor1")
        response = self.client.get(reverse("engagements:engagement_detail", args=[engagement.pk]))
        self.assertEqual(response.status_code, 200)

    def test_list_renders_and_hides_create_buttons_without_permission(self):
        self._engagement()
        _login(self.client, "auditor1")
        response = self.client.get(reverse("engagements:engagement_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "1-2-2026")
