from datetime import timedelta

from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record
from apps.engagements.models import Engagement, next_sequence
from apps.findings.import_attribution import correct_legacy_imported_approvals
from apps.findings.models import Finding, Impact, Likelihood, RiskCategory, RootCauseCategory, Source, Status
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.universe.models import AuditableEntity

from tests.base import BaseUserTestCase, make_user


class ImportApproverMigrationBase(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.head = make_user("mig_head", role_code="head")
        self.supervisor = make_user("mig_supervisor", role_code="supervisor")
        self.importer = make_user("mig_importer", role_code="supervisor")
        entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=MandatoryReference.objects.get(code="iso_27001"),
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
            linked_entity=entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )

    def create_finding(self, **overrides):
        params = dict(
            engagement=self.engagement,
            title_ar="ملاحظة مستوردة سابقاً",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="السبب",
            effect="الأثر",
            statement="نص الملاحظة",
            recommendation_summary="التوصية",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            prepared_by=self.importer,
        )
        params.update(overrides)
        return Finding.objects.create(**params)

    def record_import_event(self, finding, event_code, actor, batch_id="42", **detail):
        record(
            event_code,
            actor=actor,
            object_type="findings.Finding",
            object_id=str(finding.pk),
            batch_id=batch_id,
            engagement_number=self.engagement.engagement_number,
            **detail,
        )
        return AuditEvent.objects.get(
            event_code=event_code, object_type="findings.Finding", object_id=str(finding.pk)
        )

    def stamp_approval(self, finding, approver, when, historically_imported=False):
        Finding.objects.filter(pk=finding.pk).update(
            status=Status.APPROVED,
            approved_by=approver,
            approved_at=when,
            historically_imported=historically_imported,
        )


class LegacyCreatedAttributionTests(ImportApproverMigrationBase):
    def test_created_misattributed_approval_is_corrected(self):
        finding = self.create_finding()
        event = self.record_import_event(finding, "report_import_finding_created", self.importer, batch_id="77")
        self.stamp_approval(finding, self.importer, event.created_at)

        corrected = correct_legacy_imported_approvals()

        self.assertEqual(corrected, 1)
        finding.refresh_from_db()
        self.assertTrue(finding.historically_imported)
        self.assertIsNone(finding.approved_by)
        self.assertIsNone(finding.approved_at)
        self.assertTrue(
            AuditEvent.objects.filter(
                event_code="finding_import_approver_corrected", object_id=str(finding.pk)
            ).exists()
        )

    def test_created_approval_after_import_is_preserved(self):
        finding = self.create_finding()
        event = self.record_import_event(finding, "report_import_finding_created", self.importer)
        self.stamp_approval(finding, self.importer, event.created_at + timedelta(days=1))

        corrected = correct_legacy_imported_approvals()

        self.assertEqual(corrected, 0)
        finding.refresh_from_db()
        self.assertFalse(finding.historically_imported)
        self.assertEqual(finding.approved_by, self.importer)
        self.assertIsNotNone(finding.approved_at)

    def test_created_event_without_batch_id_is_ignored(self):
        finding = self.create_finding()
        event = self.record_import_event(finding, "report_import_finding_created", self.importer, batch_id="")
        self.stamp_approval(finding, self.importer, event.created_at)

        self.assertEqual(correct_legacy_imported_approvals(), 0)
        finding.refresh_from_db()
        self.assertEqual(finding.approved_by, self.importer)


class LegacyUpdatedAttributionTests(ImportApproverMigrationBase):
    def test_updated_misattributed_approval_is_corrected(self):
        finding = self.create_finding()
        stamped_at = timezone.now() - timedelta(days=2)
        event = self.record_import_event(
            finding,
            "report_import_finding_updated",
            self.importer,
            batch_id="9",
            old={"approved_by": None, "approved_at": None},
            new={"approved_by": str(self.importer.pk), "approved_at": stamped_at.isoformat()},
        )
        self.assertFalse(event.detail["batch_id"] is None)
        self.stamp_approval(finding, self.importer, stamped_at)

        corrected = correct_legacy_imported_approvals()

        self.assertEqual(corrected, 1)
        finding.refresh_from_db()
        self.assertTrue(finding.historically_imported)
        self.assertIsNone(finding.approved_by)
        self.assertIsNone(finding.approved_at)
        self.assertTrue(
            AuditEvent.objects.filter(
                event_code="finding_import_approver_corrected", object_id=str(finding.pk)
            ).exists()
        )

    def test_updated_approval_changed_since_import_is_preserved(self):
        finding = self.create_finding()
        stamped_at = timezone.now() - timedelta(days=2)
        self.record_import_event(
            finding,
            "report_import_finding_updated",
            self.importer,
            batch_id="9",
            old={"approved_by": None, "approved_at": None},
            new={"approved_by": str(self.importer.pk), "approved_at": stamped_at.isoformat()},
        )
        self.stamp_approval(finding, self.importer, stamped_at + timedelta(days=1))

        self.assertEqual(correct_legacy_imported_approvals(), 0)
        finding.refresh_from_db()
        self.assertEqual(finding.approved_by, self.importer)

    def test_updated_import_of_draft_row_does_not_touch_real_approver(self):
        finding = self.create_finding()
        real_approver = self.head
        event_time = timezone.now() - timedelta(days=2)
        self.record_import_event(
            finding,
            "report_import_finding_updated",
            self.importer,
            batch_id="9",
            old={"status": "draft"},
            new={"status": "approved"},
        )
        self.stamp_approval(finding, real_approver, event_time)

        self.assertEqual(correct_legacy_imported_approvals(), 0)
        finding.refresh_from_db()
        self.assertEqual(finding.approved_by, real_approver)


class LegacyAttributionGuardsTests(ImportApproverMigrationBase):
    def test_different_approver_is_preserved(self):
        finding = self.create_finding()
        event = self.record_import_event(finding, "report_import_finding_created", self.importer)
        self.stamp_approval(finding, self.head, event.created_at)

        self.assertEqual(correct_legacy_imported_approvals(), 0)
        finding.refresh_from_db()
        self.assertEqual(finding.approved_by, self.head)
        self.assertFalse(finding.historically_imported)

    def test_already_historical_finding_is_untouched(self):
        finding = self.create_finding()
        event = self.record_import_event(finding, "report_import_finding_created", self.importer)
        self.stamp_approval(finding, self.importer, event.created_at, historically_imported=True)

        self.assertEqual(correct_legacy_imported_approvals(), 0)
        finding.refresh_from_db()
        self.assertTrue(finding.historically_imported)
        self.assertEqual(finding.approved_by, self.importer)

    def test_draft_and_deleted_findings_are_skipped(self):
        draft = self.create_finding(title_ar="مسودة مستوردة")
        self.record_import_event(draft, "report_import_finding_created", self.importer)
        Finding.objects.filter(pk=draft.pk).update(approved_by=self.importer)

        deleted = self.create_finding(title_ar="ملاحظة محذوفة")
        deleted_event = self.record_import_event(deleted, "report_import_finding_created", self.importer)
        self.stamp_approval(deleted, self.importer, deleted_event.created_at)
        Finding.objects.filter(pk=deleted.pk).update(is_deleted=True)

        self.assertEqual(correct_legacy_imported_approvals(), 0)
        draft.refresh_from_db()
        self.assertEqual(draft.status, Status.DRAFT)
        self.assertEqual(draft.approved_by, self.importer)
        deleted.refresh_from_db()
        self.assertEqual(deleted.approved_by, self.importer)

    def test_correction_is_idempotent(self):
        finding = self.create_finding()
        event = self.record_import_event(finding, "report_import_finding_created", self.importer, batch_id="5")
        self.stamp_approval(finding, self.importer, event.created_at)

        self.assertEqual(correct_legacy_imported_approvals(), 1)
        self.assertEqual(correct_legacy_imported_approvals(), 0)
        self.assertEqual(
            AuditEvent.objects.filter(event_code="finding_import_approver_corrected").count(), 1
        )
