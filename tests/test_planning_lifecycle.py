from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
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
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


def _add_item(plan, user, sequence=1):
    entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
    reference = MandatoryReference.objects.get(code="iso_27001")
    return PlanItem.objects.create(
        annual_plan=plan,
        sequence=sequence,
        activity_name="تدقيق حوكمة تقنية المعلومات",
        quarter="q1",
        linked_entity=entity,
        audit_type="technical",
        audit_method="desk",
        mandatory_reference=reference,
        created_by=user,
    )


def _approve_internally(plan, user):
    plan.status = "internally_approved"
    plan.internal_approved_at = timezone.now()
    plan.internal_approved_by = user
    plan.save()
    return plan


def _make_effective(plan, user):
    _approve_internally(plan, user)
    plan.external_decision_date = timezone.now().date()
    plan.external_decision_ref = plan.external_decision_ref or "قرار الإدارة العليا"
    plan.external_decision_recorded_by = user
    plan.external_decision_recorded_at = timezone.now()
    plan.status = "effective"
    plan.save()
    return plan


PLAN_POST_DATA = {
    "year": "2026",
    "title_ar": "الخطة السنوية للتدقيق الداخلي 2026",
    "title_en": "",
}


class PlanLifecycleViewTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def test_supervisor_creates_plan_and_event_logged_with_ip_and_id(self):
        make_user("planner", "supervisor")
        _login(self.client, "planner")
        response = self.client.post(reverse("planning:plan_create"), PLAN_POST_DATA)
        self.assertEqual(response.status_code, 302)
        plan = AnnualPlan.objects.get(year=2026)
        self.assertEqual(plan.status, "draft")
        event = self.assertInAuditLog("annual_plan_created", username="planner")
        self.assertEqual(event.object_id, str(plan.id))
        self.assertIsNotNone(event.ip_address)

    def test_head_approves_internally_and_event_logged(self):
        head = make_user("chief", "head")
        planner = make_user("planner", "supervisor")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=planner)
        _add_item(plan, planner)
        _login(self.client, "chief")
        response = self.client.post(reverse("planning:plan_internal_approve", args=[plan.pk]))
        self.assertEqual(response.status_code, 302)
        plan.refresh_from_db()
        self.assertEqual(plan.status, "internally_approved")
        self.assertEqual(plan.internal_approved_by, head)
        self.assertIsNotNone(plan.internal_approved_at)
        self.assertInAuditLog("annual_plan_internally_approved", username="chief")

    def test_supervisor_cannot_approve_by_direct_request(self):
        head = make_user("chief", "head")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=head)
        _add_item(plan, head)
        make_user("planner", "supervisor")
        _login(self.client, "planner")
        response = self.client.post(reverse("planning:plan_internal_approve", args=[plan.pk]))
        self.assertEqual(response.status_code, 302)
        plan.refresh_from_db()
        self.assertEqual(plan.status, "draft")
        self.assertIsNone(plan.internal_approved_by)
        self.assertFalse(AuditEvent.objects.filter(event_code="annual_plan_internally_approved").exists())

    def test_decision_recorded_makes_effective_and_archives_previous(self):
        head = make_user("chief", "head")
        previous = AnnualPlan.objects.create(year=2025, title_ar="الخطة 2025", created_by=head)
        _make_effective(previous, head)
        planner = make_user("planner", "supervisor")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=planner)
        _add_item(plan, planner)
        _login(self.client, "chief")
        self.client.post(reverse("planning:plan_internal_approve", args=[plan.pk]))
        response = self.client.post(
            reverse("planning:plan_record_decision", args=[plan.pk]),
            {"external_decision_date": "2026-01-15", "external_decision_ref": "قرار الإدارة العليا 25 لسنة 2026"},
        )
        self.assertEqual(response.status_code, 302)
        plan.refresh_from_db()
        previous.refresh_from_db()
        self.assertEqual(plan.status, "effective")
        self.assertEqual(plan.external_decision_ref, "قرار الإدارة العليا 25 لسنة 2026")
        self.assertEqual(plan.external_decision_recorded_by, head)
        self.assertEqual(previous.status, "archived")
        self.assertInAuditLog("annual_plan_decision_recorded", username="chief")
        self.assertInAuditLog("annual_plan_archived", username="chief")

    def test_decision_without_ref_rejected(self):
        head = make_user("chief", "head")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=head)
        _add_item(plan, head)
        _approve_internally(plan, head)
        _login(self.client, "chief")
        response = self.client.post(
            reverse("planning:plan_record_decision", args=[plan.pk]),
            {"external_decision_date": "2026-01-15", "external_decision_ref": ""},
        )
        self.assertEqual(response.status_code, 302)
        plan.refresh_from_db()
        self.assertEqual(plan.status, "internally_approved")
        self.assertEqual(plan.external_decision_ref, "")

    def test_plan_edit_rejected_after_internal_approval(self):
        head = make_user("chief", "head")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=head)
        _add_item(plan, head)
        _approve_internally(plan, head)
        _login(self.client, "chief")
        response = self.client.post(
            reverse("planning:plan_edit", args=[plan.pk]),
            {"year": "2027", "title_ar": "عنوان مغاير", "title_en": ""},
        )
        self.assertEqual(response.status_code, 302)
        plan.refresh_from_db()
        self.assertEqual(plan.year, 2026)
        self.assertEqual(plan.status, "internally_approved")
        self.assertFalse(AuditEvent.objects.filter(event_code="annual_plan_updated").exists())

    def test_plan_list_shows_existing_plans_for_head_and_supervisor(self):
        head = make_user("chief", "head")
        AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=head)
        _login(self.client, "chief")
        response = self.client.get(reverse("planning:plan_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "الخطة 2026")
        self.assertNotContains(response, "لا توجد خطط سنوية بعد.")
        self.client.logout()
        make_user("deputy", "supervisor")
        _login(self.client, "deputy")
        response = self.client.get(reverse("planning:plan_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "الخطة 2026")

    def test_role_matrix_on_planning_urls(self):
        head = make_user("chief", "head")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=head)
        make_user("plain_auditor", "auditor")
        _login(self.client, "plain_auditor")
        self.assertEqual(self.client.get(reverse("planning:plan_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("planning:plan_detail", args=[plan.pk])).status_code, 403)
        self.client.logout()
        make_user("app_admin", "sysadmin")
        _login(self.client, "app_admin")
        self.assertEqual(self.client.get(reverse("planning:plan_list")).status_code, 403)
        self.client.logout()
        make_user("client_user", "auditee")
        _login(self.client, "client_user")
        self.assertEqual(self.client.get(reverse("planning:plan_list")).status_code, 403)
        self.client.logout()
        make_user("read_only", "viewer")
        _login(self.client, "read_only")
        self.assertEqual(self.client.get(reverse("planning:plan_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("planning:plan_detail", args=[plan.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("planning:plan_create")).status_code, 403)
