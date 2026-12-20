from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.test import TestCase

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.engagements.access import can_modify_engagement, can_write_engagement, engagement_for_write
from apps.engagements.models import Engagement, EngagementMember, EngagementStatus, next_sequence
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.universe.models import AuditableEntity
from tests.base import make_user


class EngagementAccessHelperTests(TestCase):
    def setUp(self):
        SeedRoles().handle()
        self.div_a, self.div_b = "financial_audit", "it_payment_systems"
        self.head = make_user("acc_head", "head")
        self.sup_a = make_user("acc_sup_a", "supervisor", division=self.div_a)
        self.sup_b = make_user("acc_sup_b", "supervisor", division=self.div_b)
        self.member = make_user("acc_member", "auditor", division=self.div_a)
        self.outsider = make_user("acc_outsider", "auditor", division=self.div_a)
        self.viewer = make_user("acc_viewer", "viewer")
        entity = AuditableEntity.objects.create(name_ar="جهة اختبار النطاق", entity_type="department")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="نشاط اختبار النطاق",
            quarter="q2",
            linked_entity=entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=MandatoryReference.objects.get(code="iso_27001"),
            planned_hours=40,
            created_by=self.head,
            updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=item,
            division=self.div_a,
            title_ar="مهمة اختبار النطاق",
            linked_entity=entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=40,
            lead_supervisor=self.sup_a,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.member)

    def test_write_scope(self):
        self.assertTrue(can_write_engagement(self.head, self.engagement))
        self.assertTrue(can_write_engagement(self.sup_a, self.engagement))
        self.assertTrue(can_write_engagement(self.member, self.engagement))
        self.assertFalse(can_write_engagement(self.sup_b, self.engagement))
        self.assertFalse(can_write_engagement(self.outsider, self.engagement))
        self.assertFalse(can_write_engagement(self.viewer, self.engagement))

    def test_modify_scope_excludes_other_division_and_auditors(self):
        self.assertTrue(can_modify_engagement(self.head, self.engagement))
        self.assertTrue(can_modify_engagement(self.sup_a, self.engagement))
        self.assertFalse(can_modify_engagement(self.sup_b, self.engagement))
        self.assertFalse(can_modify_engagement(self.member, self.engagement))

    def test_engagement_for_write_rejects_terminal_deleted_and_outsiders(self):
        self.assertEqual(engagement_for_write(self.member, self.engagement.pk), self.engagement)
        with self.assertRaises(PermissionDenied):
            engagement_for_write(self.outsider, self.engagement.pk)
        Engagement.objects.filter(pk=self.engagement.pk).update(status=EngagementStatus.COMPLETED)
        with self.assertRaises(PermissionDenied):
            engagement_for_write(self.member, self.engagement.pk)
        self.assertEqual(
            engagement_for_write(self.member, self.engagement.pk, allow_terminal=True).pk, self.engagement.pk
        )
        Engagement.objects.filter(pk=self.engagement.pk).update(is_deleted=True)
        with self.assertRaises(Http404):
            engagement_for_write(self.member, self.engagement.pk, allow_terminal=True)
