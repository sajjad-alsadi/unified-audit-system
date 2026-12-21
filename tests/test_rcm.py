from io import StringIO
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Permission
from apps.engagements.models import WorkProgramProcedure
from apps.findings.models import Impact, Likelihood, RiskCategory, RootCauseCategory, Severity, Source, Status
from apps.rcm import services
from apps.rcm.models import (
    EngagementControl,
    FindingControlLink,
    RcmTemplateVersion,
    VersionState,
)
from tests.base import make_user
from tests.test_reports import _login_client


class RcmBaseCase(TestCase):
    """أساس مشترك يبني الأدوار والمستخدمين والمهمة والقالب."""

    def setUp(self):
        self._setup_core()

    def _setup_core(self):
        call_command("seed_roles", stdout=StringIO())
        self.head = make_user("rcm_head", role_code="head")
        self.supervisor = make_user("rcm_sup", role_code="supervisor")
        self.auditor = make_user("rcm_aud", role_code="auditor")
        self.head2 = make_user("rcm_head2", role_code="head")
        self._make_engagement()
        self.template, self.version = services.create_template(
            self.supervisor, "قالب تدقيق تقني", "technical"
        )

    def _make_engagement(self):
        from apps.engagements.models import Engagement, next_sequence
        from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
        from apps.universe.models import AuditableEntity

        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة", created_by=self.head)
        plan.status = "internally_approved"
        plan.internal_approved_at = timezone.now()
        plan.internal_approved_by = self.head
        plan.save()
        plan.external_decision_date = timezone.localdate()
        plan.external_decision_ref = "قرار"
        plan.external_decision_recorded_by = self.head
        plan.external_decision_recorded_at = timezone.now()
        plan.status = "effective"
        plan.save()
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق تقني",
            quarter="q1",
            linked_entity=AuditableEntity.objects.create(name_ar="قسم", entity_type="department"),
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
            quarter="q1",
            plan_item=item,
            division="it_audit",
            title_ar="مهمة RCM",
            linked_entity=item.linked_entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=40,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )

    def _build_children(self):
        self.risk = services.add_risk(self.supervisor, self.version, 1, "خطر الأنظمة")
        self.control = services.add_control(self.supervisor, self.risk, 1, "ضابط النسخ الاحتياطي")
        self.procedure = services.add_procedure(self.supervisor, self.control, 1, "اختبار الاستعادة")

    def _approve(self, approver=None):
        self._build_children()
        services.submit_review(self.version, self.supervisor)
        services.record_review(self.version, self.head)
        services.approve_version(self.version, approver or self.head2)
        self.version.refresh_from_db()

    def _make_finding(self, finding_number=1, **extra):
        from apps.findings.models import Finding

        fields = dict(
            engagement=self.engagement,
            prepared_by=self.head,
            finding_number=str(finding_number),
            title_ar="ملاحظة",
            statement="الواقع",
            cause="السبب",
            effect="الأثر",
            recommendation_summary="التوصية",
            finding_type="operating_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            severity=Severity.HIGH,
        )
        fields.update(extra)
        instance = Finding(**fields)
        instance._refresh_derived()
        instance.status = Status.APPROVED
        instance.approved_by = self.head
        instance.approved_at = timezone.now()
        Finding.objects.bulk_create([instance])
        return Finding.objects.get(pk=instance.pk)


class RcmWorkflowTests(RcmBaseCase):

    def test_created_version_is_draft_number_one(self):
        self.assertEqual(self.version.state, VersionState.DRAFT)
        self.assertEqual(self.version.version_no, 1)

    def test_full_lifecycle_approves_and_freezes(self):
        self._approve()
        self.assertEqual(self.version.state, VersionState.APPROVED)
        self.assertIsNotNone(self.version.effective_from)
        with self.assertRaises(ValidationError):
            services.add_risk(self.supervisor, self.version, 2, "خطر جديد")

    def test_creator_cannot_review_own_version(self):
        self._build_children()
        services.submit_review(self.version, self.supervisor)
        with self.assertRaises(PermissionDenied):
            services.record_review(self.version, self.supervisor)

    def test_creator_cannot_approve_own_version(self):
        self._build_children()
        services.submit_review(self.version, self.supervisor)
        services.record_review(self.version, self.head)
        with self.assertRaises(PermissionDenied):
            services.approve_version(self.version, self.supervisor)

    def test_invalid_state_transition_rejected(self):
        with self.assertRaises(ValueError):
            services.approve_version(self.version, self.head2)

    def test_new_draft_from_approved_copies_children(self):
        self._approve()
        draft = services.new_draft_from(self.version, self.supervisor)
        self.assertEqual(draft.version_no, 2)
        self.assertEqual(draft.state, VersionState.DRAFT)
        self.assertEqual(draft.risks.count(), 1)
        self.assertEqual(self.version.risks.count(), 1)
        new_risk = draft.risks.get()
        self.assertNotEqual(new_risk.pk, self.risk.pk)
        self.assertEqual(new_risk.controls.get().procedures.count(), 1)


class RcmCopyTests(RcmBaseCase):

    def test_copy_to_engagement_deep_with_source_refs(self):
        self._approve()
        services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        copy = EngagementControl.objects.get(engagement=self.engagement)
        self.assertEqual(copy.source_control, self.control)
        self.assertEqual(copy.engagement, self.engagement)
        self.assertEqual(copy.procedures.count(), 1)
        self.assertEqual(copy.procedures.get().source_procedure, self.procedure)

    def test_copy_twice_rejected(self):
        self._approve()
        services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        with self.assertRaises(ValueError):
            services.copy_to_engagement(self.version, self.engagement, self.supervisor)

    def test_template_update_does_not_touch_copies(self):
        self._approve()
        services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        draft = services.new_draft_from(self.version, self.supervisor)
        services.add_risk(self.supervisor, draft, 2, "خطر إضافي جديد")
        self.assertEqual(EngagementControl.objects.filter(engagement=self.engagement).count(), 1)


class RcmFindingLinkTests(RcmBaseCase):

    def test_link_finding_to_control_many_to_many(self):
        self._approve()
        services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        control = EngagementControl.objects.get(engagement=self.engagement)
        finding1 = self._make_finding(finding_number=1)
        finding2 = self._make_finding(finding_number=2)
        services.link_finding(self.auditor, finding1, control)
        services.link_finding(self.auditor, finding2, control)
        self.assertEqual(control.finding_links.count(), 2)
        self.assertEqual(finding1.control_links.count(), 1)
        with self.assertRaises(ValidationError):
            services.link_finding(self.auditor, finding1, control)

    def test_cannot_link_finding_from_other_engagement(self):
        from apps.engagements.models import Engagement, next_sequence
        from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
        from apps.universe.models import AuditableEntity

        self._approve()
        services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        control = EngagementControl.objects.get(engagement=self.engagement)
        plan = AnnualPlan.objects.filter(status="effective").first()
        item2 = PlanItem.objects.create(
            annual_plan=plan,
            sequence=2,
            activity_name="مهمة أخرى",
            quarter="q1",
            linked_entity=AuditableEntity.objects.create(name_ar="قسم آخر", entity_type="department"),
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=MandatoryReference.objects.get(code="iso_27001"),
            planned_hours=40,
            created_by=self.head,
            updated_by=self.head,
        )
        other = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q1",
            plan_item=item2,
            division="it_audit",
            title_ar="مهمة أخرى",
            linked_entity=item2.linked_entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=40,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        from apps.findings.models import Finding

        finding = self._make_finding(finding_number=1)
        Finding.objects.filter(pk=finding.pk).update(engagement=other)
        finding.refresh_from_db()
        with self.assertRaises(ValidationError):
            services.link_finding(self.auditor, finding, control)


class RcmWorkProgramLinkTests(RcmBaseCase):

    def _work_procedure(self):
        from apps.engagements.models import ProgramStatus, WorkProgram

        program, _created = WorkProgram.objects.get_or_create(
            engagement=self.engagement,
            defaults={"created_by": self.head},
        )
        program.status = ProgramStatus.DRAFT
        program.save()
        return WorkProgramProcedure.objects.create(
            work_program=program,
            sequence=1,
            description="إجراء برنامج العمل",
        )

    def test_link_work_program_procedure_to_copied_procedure(self):
        self._approve()
        services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        from apps.rcm.models import EngagementProcedure

        rcm_procedure = EngagementProcedure.objects.get(engagement=self.engagement)
        work_procedure = self._work_procedure()
        services.link_work_program_procedure(work_procedure, rcm_procedure, self.supervisor)
        work_procedure.refresh_from_db()
        self.assertEqual(work_procedure.rcm_procedure, rcm_procedure)


class RcmFailureReportTests(RcmBaseCase):

    def test_aggregates_count_findings_and_repeats(self):
        from apps.findings.models import Finding

        self._approve()
        services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        control = EngagementControl.objects.get(engagement=self.engagement)
        finding = self._make_finding(finding_number=1)
        Finding.objects.filter(pk=finding.pk).update(is_repeat=True)
        services.link_finding(self.auditor, finding, control)
        rows = list(services.failure_report())
        row = next(r for r in rows if r.pk == control.pk)
        self.assertEqual(row.findings_count, 1)
        self.assertEqual(row.repeated_findings, 1)


class RcmViewTests(RcmBaseCase):
    def setUp(self):
        super().setUp()
        # الكتابة في مهمة تتطلب نطاقاً عليها (ع-07): المشرف والمدقق عضوان في الفريق
        from apps.engagements.models import EngagementMember

        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        self._build_children()
        services.submit_review(self.version, self.supervisor)
        services.record_review(self.version, self.head)
        services.approve_version(self.version, self.head2)

    def _login(self, username):
        _login_client(self.client, username)

    def test_template_list_requires_rcm_review(self):
        self._login("rcm_aud")
        response = self.client.get(reverse("rcm:template_list"))
        self.assertEqual(response.status_code, 403)

    def test_template_list_renders_for_supervisor(self):
        self._login("rcm_sup")
        response = self.client.get(reverse("rcm:template_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "قالب تدقيق تقني")

    def test_template_create_via_view(self):
        self._login("rcm_sup")
        response = self.client.post(
            reverse("rcm:template_create"),
            {"title_ar": "قالب امتثال", "audit_type": "compliance"},
            follow=True,
        )
        self.assertTrue(RcmTemplateVersion.objects.filter(template__title_ar="قالب امتثال").exists())

    def test_approve_view_rejects_creator(self):
        self._login("rcm_sup")
        version = RcmTemplateVersion.objects.create(
            template=self.template, version_no=9, created_by=self.supervisor
        )
        services.submit_review(version, self.supervisor)
        services.record_review(version, self.head)
        response = self.client.post(reverse("rcm:version_approve", args=[version.pk]))
        self.assertEqual(response.status_code, 403)

    def test_copy_view_creates_copies(self):
        self._login("rcm_sup")
        response = self.client.post(
            reverse("rcm:copy_to_engagement", args=[self.version.pk]),
            {"engagement": self.engagement.pk},
            follow=True,
        )
        self.assertTrue(EngagementControl.objects.filter(engagement=self.engagement).exists())

    def test_engagement_rcm_page_renders(self):
        self._login("rcm_aud")
        response = self.client.get(reverse("rcm:engagement_rcm", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 200)

    def test_link_finding_view(self):
        self._login("rcm_aud")
        services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        control = EngagementControl.objects.get(engagement=self.engagement)
        finding = self._make_finding(finding_number=3)
        response = self.client.post(
            reverse("rcm:link_finding", args=[self.engagement.pk]),
            {"finding": finding.pk, "control": control.pk},
            follow=True,
        )
        self.assertTrue(FindingControlLink.objects.filter(finding=finding, control=control).exists())

    def test_failure_report_view(self):
        self._login("rcm_aud")
        response = self.client.get(reverse("rcm:failure_report"))
        self.assertEqual(response.status_code, 200)
