import importlib
import io
from contextlib import redirect_stdout

from django.apps import apps as django_apps
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.findings.models import RISK_SEVERITY_MATRIX, Finding, Impact, Likelihood, Severity, Status
from apps.findings.severity_correction import recalculate_unlikely_negligible

from tests.test_import_attribution import ImportApproverMigrationBase

# PRD 4.2.2 — الأثر بالترتيب: severe high medium minor negligible
PRD_422 = {
    "confirmed": "critical critical high medium medium",
    "likely": "critical high high medium low",
    "possible": "high high medium medium low",
    "unlikely": "medium medium medium low very_low",
    "rare": "medium low low very_low very_low",
}
IMPACTS = ("severe", "high", "medium", "minor", "negligible")
EVENT = "finding_severity_corrected"


class SeverityMatrixTests(ImportApproverMigrationBase):
    def old_finding(self, **stored):
        """ملاحظة «غير محتمل × ضئيل» بالدرجة القديمة كما خُزّنت قبل التصحيح."""
        finding = self.create_finding(likelihood=Likelihood.UNLIKELY, impact=Impact.NEGLIGIBLE)
        Finding.objects.filter(pk=finding.pk).update(**{"severity": "low", **stored})
        finding.refresh_from_db()
        return finding

    def test_matrix_matches_prd(self):
        expected = {key: dict(zip(IMPACTS, row.split())) for key, row in PRD_422.items()}
        self.assertEqual(RISK_SEVERITY_MATRIX, expected)

    def test_open_findings_are_recalculated(self):
        draft = self.old_finding()
        in_treatment = self.old_finding(status=Status.IN_TREATMENT)

        numbers = recalculate_unlikely_negligible(Finding)

        self.assertCountEqual(numbers, [draft.finding_number, in_treatment.finding_number])
        for finding in (draft, in_treatment):
            finding.refresh_from_db()
            self.assertEqual(finding.severity, Severity.VERY_LOW)
            event = AuditEvent.objects.get(event_code=EVENT, object_id=str(finding.pk))
            self.assertEqual(event.username_snapshot, "system")
            self.assertEqual(event.object_type, "Finding")
            self.assertEqual(
                event.detail,
                {
                    "finding_number": finding.finding_number,
                    "previous": {"severity": "low"},
                    "new": {"severity": "very_low"},
                },
            )

    def test_closed_deleted_and_other_cells_are_untouched(self):
        closed = self.old_finding(status=Status.CLOSED)
        deleted = self.old_finding(is_deleted=True)
        minor = self.create_finding(likelihood=Likelihood.UNLIKELY, impact=Impact.MINOR)
        possible = self.create_finding(likelihood=Likelihood.POSSIBLE, impact=Impact.NEGLIGIBLE)

        self.assertEqual(recalculate_unlikely_negligible(Finding), [])

        for finding in (closed, deleted, minor, possible):
            finding.refresh_from_db()
            self.assertEqual(finding.severity, Severity.LOW)
        self.assertFalse(AuditEvent.objects.filter(event_code=EVENT).exists())

    def test_closure_days_and_materiality_do_not_change(self):
        finding = self.old_finding(
            is_material=True,
            materiality_overridden_by=self.head,
            materiality_override_reason="سبب تجريبي",
            approved_at=timezone.now(),
            approved_by=self.head,
            status=Status.APPROVED,
            closure_due_date=timezone.localdate(),
        )

        before_due = finding.closure_due_date

        recalculate_unlikely_negligible(Finding)

        finding.refresh_from_db()
        self.assertEqual(finding.severity, Severity.VERY_LOW)
        self.assertEqual(finding.standard_closure_days, 90)
        self.assertEqual(finding.closure_due_date, before_due)
        self.assertTrue(finding.is_material)

    def test_second_run_changes_nothing(self):
        self.old_finding()
        recalculate_unlikely_negligible(Finding)

        self.assertEqual(recalculate_unlikely_negligible(Finding), [])
        self.assertEqual(AuditEvent.objects.filter(event_code=EVENT).count(), 1)

    def test_migration_prints_corrected_numbers(self):
        finding = self.old_finding()
        migration = importlib.import_module("apps.findings.migrations.0010_correct_unlikely_negligible")

        with redirect_stdout(io.StringIO()) as output:
            migration.correct_severity(django_apps, None)

        self.assertIn(finding.finding_number, output.getvalue())
