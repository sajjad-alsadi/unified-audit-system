from datetime import timedelta

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.findings.models import Finding, RootCauseCategory
from apps.findings.models import FollowupRound
from apps.findings.models import FollowupRoundStatus
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import Recommendation
from apps.findings.models import RiskCategory
from apps.findings.models import Source
from apps.findings.models import Status
from apps.engagements.models import next_sequence
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.responses.models import MAX_ATTACHMENT_BYTES
from apps.responses.models import ManagementResponse
from apps.responses.models import ResponseAttachment
from apps.responses.models import ReviewDecision
from apps.responses.models import Stance
from apps.universe.models import AuditableEntity

from tests.base import BaseUserTestCase
from tests.base import make_user


def _approve(finding, approver):
    Recommendation.objects.create(
        finding=finding,
        title_ar="تحديث مصفوفة الصلاحيات",
        text_ar="يوصى بتحديث مصفوفة الصلاحيات واعتمادها سنوياً.",
    )
    finding.submitted_at = timezone.now()
    finding.submitted_by = approver
    finding.status = Status.APPROVED
    finding.approved_by = approver
    finding.save()


class ResponseLifecycleSetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.entity = AuditableEntity.objects.create(
            name_ar="قسم تقنية المعلومات", entity_type="department"
        )
        self.other_entity = AuditableEntity.objects.create(
            name_ar="شعبة التسويات", entity_type="department"
        )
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
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)

    def create_finding(self, **overrides):
        params = dict(
            engagement=self.engagement,
            title_ar="غياب مصفوفة صلاحيات مُحدَثة",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُحدَّث المصفوفة منذ عامين.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="وصول غير مصرَّح به إلى الأنظمة الحساسة.",
            statement="لا توجد مصفوفة صلاحيات معتمدة ومُحدَثة.",
            recommendation_summary="تحديث المصفوفة واعتمادها سنوياً.",
            prepared_by=self.auditor,
        )
        params.update(overrides)
        finding = Finding.objects.create(**params)
        Recommendation.objects.create(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يوصى بتحديث مصفوفة الصلاحيات واعتمادها سنوياً.",
        )
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.supervisor
        finding.status = Status.APPROVED
        finding.approved_by = self.supervisor
        finding.save()
        return finding

    def send_to_auditee(self, finding, deadline=None):
        finding.status = Status.SENT_TO_AUDITEE
        finding.sent_to_auditee_at = timezone.now()
        finding.response_deadline = deadline or timezone.now() + timedelta(days=3)
        finding.save()
        finding.status = Status.AWAITING_RESPONSE
        finding.save()
        return finding

    def create_response(self, finding, **overrides):
        params = dict(
            finding=finding,
            stance=Stance.AGREE,
            processing_plan="خطة تحديث المصفوفة خلال الربع القادم.",
            target_date=timezone.localdate() + timedelta(days=60),
            response_deadline=finding.response_deadline or timezone.now() + timedelta(days=3),
            submitted_by=self.auditee_user(),
        )
        params.update(overrides)
        return ManagementResponse.objects.create(**params)

    def auditee_user(self):
        if not hasattr(self, "_auditee"):
            self._auditee = make_user("client1", "auditee")
        return self._auditee


class ManagementResponseModelTests(ResponseLifecycleSetup):
    def test_version_sequence_per_finding(self):
        finding = self.send_to_auditee(self.create_finding())
        first = self.create_response(finding)
        second = self.create_response(
            finding,
            stance=Stance.OBJECT,
            processing_plan="",
            target_date=None,
            objection_justification="التصميم يغطي المتطلبات.",
        )
        self.assertEqual(first.version, 1)
        self.assertEqual(second.version, 2)

    def test_response_only_on_awaiting_response(self):
        finding = self.create_finding()
        with self.assertRaises(ValidationError):
            self.create_response(finding)

    def test_agree_requires_plan_and_target_date(self):
        finding = self.send_to_auditee(self.create_finding())
        with self.assertRaises(ValidationError):
            self.create_response(finding, processing_plan="", target_date=None)

    def test_agree_forbids_objection_justification(self):
        finding = self.send_to_auditee(self.create_finding())
        with self.assertRaises(ValidationError):
            self.create_response(finding, objection_justification="غير مقبول")

    def test_object_requires_justification(self):
        finding = self.send_to_auditee(self.create_finding())
        with self.assertRaises(ValidationError):
            self.create_response(
                finding,
                stance=Stance.OBJECT,
                processing_plan="",
                target_date=None,
                objection_justification="  ",
            )

    def test_target_date_not_before_submission(self):
        finding = self.send_to_auditee(self.create_finding())
        with self.assertRaises(ValidationError):
            self.create_response(finding, target_date=timezone.localdate() - timedelta(days=1))

    def test_immutable_after_save(self):
        finding = self.send_to_auditee(self.create_finding())
        response = self.create_response(finding)
        response.processing_plan = "تعديل لاحق"
        with self.assertRaises(ValidationError):
            response.save()
        with self.assertRaises(ValidationError):
            response.save(update_fields=["processing_plan"])

    def test_delete_raises_and_cancel_is_logical(self):
        finding = self.send_to_auditee(self.create_finding())
        response = self.create_response(finding)
        with self.assertRaises(ValidationError):
            response.delete()
        response.cancel(self.auditee_user())
        self.assertTrue(response.is_deleted)
        self.assertEqual(response.deleted_by, self.auditee_user())
        self.assertIsNotNone(response.deleted_at)
        self.assertTrue(ManagementResponse.objects.filter(pk=response.pk).exists())
        with self.assertRaises(ValidationError):
            response.cancel(self.auditee_user())

    def test_review_written_once(self):
        finding = self.send_to_auditee(self.create_finding())
        response = self.create_response(finding)
        response.record_review(
            self.supervisor, ReviewDecision.ACCEPTED, "الخطة مجدية."
        )
        self.assertEqual(response.review_decision, ReviewDecision.ACCEPTED)
        self.assertEqual(response.reviewed_by, self.supervisor)
        self.assertIsNotNone(response.reviewed_at)
        with self.assertRaises(ValidationError):
            response.record_review(self.supervisor, ReviewDecision.OBJECTION_KEPT)

    def test_str_contains_version(self):
        finding = self.send_to_auditee(self.create_finding())
        response = self.create_response(finding)
        self.assertIn("v1", str(response))


class ResponseAttachmentModelTests(ResponseLifecycleSetup):
    def create_attachment(self, response, **overrides):
        params = dict(
            response=response,
            file="response_attachments/x/proof.pdf",
            original_name="proof.pdf",
            size_bytes=1024,
            content_type="application/pdf",
            sha256="a" * 64,
            uploaded_by=self.auditee_user(),
        )
        params.update(overrides)
        return ResponseAttachment.objects.create(**params)

    def test_attachment_within_limit(self):
        finding = self.send_to_auditee(self.create_finding())
        response = self.create_response(finding)
        attachment = self.create_attachment(response)
        self.assertEqual(attachment.size_bytes, 1024)

    def test_attachment_over_limit_rejected(self):
        finding = self.send_to_auditee(self.create_finding())
        response = self.create_response(finding)
        with self.assertRaises(ValidationError):
            self.create_attachment(response, size_bytes=MAX_ATTACHMENT_BYTES + 1)
        with self.assertRaises(ValidationError):
            self.create_attachment(response, size_bytes=0)

    def test_attachment_immutable_and_logical_delete(self):
        finding = self.send_to_auditee(self.create_finding())
        response = self.create_response(finding)
        attachment = self.create_attachment(response)
        attachment.original_name = "changed.pdf"
        with self.assertRaises(ValidationError):
            attachment.save()
        with self.assertRaises(ValidationError):
            attachment.delete()
        attachment.archive(self.auditee_user())
        self.assertTrue(attachment.is_deleted)
        self.assertTrue(ResponseAttachment.objects.filter(pk=attachment.pk).exists())


class FindingStateTransitionTests(ResponseLifecycleSetup):
    def test_full_lifecycle_through_new_states(self):
        finding = self.send_to_auditee(self.create_finding())
        self.assertEqual(finding.status, Status.AWAITING_RESPONSE)
        finding.status = Status.RESPONDED
        finding.save()
        finding.status = Status.IN_TREATMENT
        finding.save()
        self.assertIsNone(finding.closed_at)
        with self.assertRaises(ValidationError):
            finding.status = Status.CLOSED
            finding.save()
        finding.status = Status.IN_TREATMENT
        recommendation = finding.recommendations.filter(is_deleted=False).first()
        FollowupRound.objects.create(
            recommendation=recommendation,
            status=FollowupRoundStatus.IN_PROGRESS,
            created_by=self.auditor,
        )
        finding.status = Status.CLOSED
        finding.save()
        self.assertIsNotNone(finding.closed_at)

    def test_clarification_returns_to_awaiting_response(self):
        finding = self.send_to_auditee(self.create_finding())
        finding.status = Status.RESPONDED
        finding.save()
        finding.status = Status.AWAITING_RESPONSE
        finding.save()
        self.assertEqual(finding.status, Status.AWAITING_RESPONSE)

    def test_objection_kept_closes_from_responded(self):
        finding = self.send_to_auditee(self.create_finding())
        finding.status = Status.RESPONDED
        finding.save()
        finding.status = Status.CLOSED
        finding.save()
        self.assertIsNotNone(finding.closed_at)

    def test_forbidden_transitions_rejected(self):
        finding = self.create_finding()
        finding.status = Status.DRAFT
        finding.approved_by = None
        finding.approved_at = None
        finding.return_reason = "سبب الإعادة للتعديل"
        finding.save()
        with self.assertRaises(ValidationError):
            finding.status = Status.SENT_TO_AUDITEE
            finding.save()
        finding2 = self.send_to_auditee(self.create_finding())
        with self.assertRaises(ValidationError):
            finding2.status = Status.IN_TREATMENT
            finding2.save()
        finding2.status = Status.RESPONDED
        finding2.save()
        finding2.status = Status.CLOSED
        finding2.save()
        with self.assertRaises(ValidationError):
            finding2.status = Status.AWAITING_RESPONSE
            finding2.save()

    def test_recommendation_status_follows_new_states(self):
        finding = self.send_to_auditee(self.create_finding())
        self.assertEqual(
            finding.recommendations.first().status, Status.AWAITING_RESPONSE
        )
        finding.status = Status.RESPONDED
        finding.save()
        self.assertEqual(
            finding.recommendations.first().status, Status.RESPONDED
        )


class SendPermissionTests(ResponseLifecycleSetup):
    def test_send_to_auditee_permission_holders(self):
        self.assertTrue(self.head.has_permission("finding.send_to_auditee"))
        self.assertTrue(self.supervisor.has_permission("finding.send_to_auditee"))
        self.assertFalse(self.auditor.has_permission("finding.send_to_auditee"))

    def test_auditee_role_has_no_permissions(self):
        self.assertFalse(self.auditee_user().has_permission("finding.send_to_auditee"))
        self.assertFalse(self.auditee_user().has_permission("finding.write"))


class UserEntityBindingTests(ResponseLifecycleSetup):
    def test_entity_allowed_for_auditee(self):
        user = make_user("client2", "auditee")
        user.entity = self.entity
        user.full_clean()
        user.save()
        user.refresh_from_db()
        self.assertEqual(user.entity, self.entity)

    def test_entity_forbidden_for_non_auditee(self):
        user = make_user("plain_auditor2", "auditor")
        user.entity = self.entity
        with self.assertRaises(ValidationError) as ctx:
            user.full_clean()
        self.assertIn("entity", ctx.exception.message_dict)

    def test_auditee_users_related_name(self):
        user = make_user("client3", "auditee", entity=self.entity)
        self.assertIn(user, self.entity.auditee_users.all())


class UserCreateFormEntityTests(ResponseLifecycleSetup):
    # ع-12: الكيان صار جزءاً من طلب إنشاء الحساب المعتمد (AccessRequestForm) لا من نموذج المنفّذ.
    def test_form_rejects_entity_for_non_auditee(self):
        from apps.accounts.forms import AccessRequestForm
        from apps.accounts.models import Role

        form = AccessRequestForm(
            data={
                "request_type": "create_account",
                "target_username": "newone",
                "target_email": "newone@alsaqi.iq",
                "target_role": Role.objects.get(code="auditor").pk,
                "target_division": "financial_audit",
                "target_entity": self.entity.pk,
            }
        )
        self.assertFalse(form.is_valid())
        self.assertTrue(
            any("الكيان" in message for message in form.non_field_errors())
        )

    def test_form_accepts_entity_for_auditee(self):
        from apps.accounts.forms import AccessRequestForm
        from apps.accounts.models import Role

        form = AccessRequestForm(
            data={
                "request_type": "create_account",
                "target_username": "client9",
                "target_email": "client9@alsaqi.iq",
                "target_role": Role.objects.get(code="auditee").pk,
                "target_division": "",
                "target_entity": self.entity.pk,
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
