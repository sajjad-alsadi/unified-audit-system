from unittest import mock
import csv
import io

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.findings.models import Finding, RootCauseCategory, Status
from apps.txn_analysis.models import (
    SuggestedExemption,
    TxnBatch,
    TxnBatchState,
    TxnRecord,
    TxnRule,
)
from apps.txn_analysis.services import (
    commit_batch,
    convert_exemption,
    approve_rule,
    disable_rule,
    mask_pans,
    new_rule_version,
    parse_txn_rows,
    preview_batch,
)
from tests.base import make_user
from tests.test_reports import _login_client


def _txn_csv(rows, name="txns.csv", header=("seq", "reference", "occurred_at", "amount", "description")):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    for row in rows:
        writer.writerow(row)
    return SimpleUploadedFile(name, buffer.getvalue().encode("utf-8"), "text/csv")


def _row(seq, reference, occurred_at, amount, description=""):
    return [seq, reference, occurred_at, amount, description]


class TxnBaseCase(TestCase):
    def setUp(self):
        call_command("seed_roles", stdout=io.StringIO())
        self.head = make_user("txn_head", role_code="head")
        self.supervisor = make_user("txn_sup", role_code="supervisor")
        self.auditor = make_user("txn_aud", role_code="auditor")
        self.viewer = make_user("txn_view", role_code="viewer")
        self._make_engagement()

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
            activity_name="تدقيق معاملات",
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
            title_ar="مهمة المعاملات",
            linked_entity=item.linked_entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=40,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )

    def _csv(self, rows, name="txns.csv", header=("seq", "reference", "occurred_at", "amount", "description")):
        return _txn_csv(rows, name=name, header=header)

    def _commit(self, rows, name="txns.csv", user=None):
        batch = preview_batch(self.engagement, self._csv(rows, name=name), user or self.head)
        created, exemptions = commit_batch(batch, user or self.head)
        batch.refresh_from_db()
        return batch, created, exemptions


class MaskingTests(TxnBaseCase):
    def test_masks_full_pan_like_sequence(self):
        masked = mask_pans("بطاقة 4111111111111111 في الوصف")
        self.assertEqual(masked, "بطاقة 411111******1111 في الوصف")

    def test_keeps_short_numbers(self):
        self.assertEqual(mask_pans("فاتورة 12345 مبلغ 678"), "فاتورة 12345 مبلغ 678")

    def test_masks_with_separators(self):
        masked = mask_pans("4111 1111 1111 1111")
        self.assertEqual(masked, "411111******1111")


class ParsingTests(TxnBaseCase):
    def test_parses_valid_rows(self):
        rows = [_row(1, "T-1", "2026-03-08 10:30", "1500.50", "شراء")]
        parsed = parse_txn_rows(self._csv(rows))
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["errors"], [])
        self.assertEqual(parsed[0]["data"]["reference"], "T-1")
        self.assertEqual(parsed[0]["data"]["amount"], 1500.5)
        self.assertIn("+03", parsed[0]["data"]["occurred_at"])

    def test_rejects_seconds_and_trailing_timestamp_content(self):
        for value in ("2026-01-01 12:00junk", "2026-01-01 12:00:59", "2026-01-01T12:00XYZ"):
            with self.subTest(value=value):
                parsed = parse_txn_rows(self._csv([_row(1, "T-1", value, "100")]))
                self.assertTrue(parsed[0]["errors"])

    def test_accepts_iso_t_with_minute_precision(self):
        parsed = parse_txn_rows(self._csv([_row(1, "T-1", "2026-01-01T12:00", "100")]))
        self.assertEqual(parsed[0]["errors"], [])

    def test_missing_mandatory_columns_rejected(self):
        with self.assertRaises(ValidationError):
            parse_txn_rows(self._csv([_row(1, "T-1", "2026-03-08 10:30", "5")], header=("seq", "reference")))

    def test_failed_rows_are_reported_not_raised(self):
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(2, "", "وقت غير صالح", "ليس رقماً"),
        ]
        parsed = parse_txn_rows(self._csv(rows))
        self.assertEqual(len(parsed[0]["errors"]), 0)
        self.assertEqual(len(parsed[1]["errors"]), 3)

    def test_empty_amount_cell_is_reported_as_error(self):
        rows = [_row(1, "T-1", "2026-03-08 10:30", "")]
        parsed = parse_txn_rows(self._csv(rows))
        self.assertEqual(len(parsed[0]["errors"]), 1)
        self.assertIsNone(parsed[0]["data"]["amount"])

    def test_rows_over_limit_rejected_not_truncated(self):
        rows = [_row(i, f"T-{i}", "2026-03-08 10:30", "100") for i in range(1, 5)]
        with mock.patch("apps.txn_analysis.services.MAX_TXN_ROWS", 3):
            with self.assertRaises(ValidationError):
                parse_txn_rows(self._csv(rows))
        self.assertEqual(TxnBatch.objects.count(), 0)

    def test_rejects_non_csv_extension(self):
        file = SimpleUploadedFile("txns.txt", b"reference\nT-1\n", "text/plain")
        with self.assertRaises(ValidationError):
            parse_txn_rows(file)

    def test_rejects_empty_file(self):
        with self.assertRaises(ValidationError):
            parse_txn_rows(self._csv([]))

    def test_rejects_file_with_valid_pan(self):
        rows = [_row(1, "T-1", "2026-03-08 10:30", "100", "4111111111111111")]
        with self.assertRaises(ValidationError):
            parse_txn_rows(self._csv(rows))

    def test_description_pan_masked_before_save(self):
        rows = [_row(1, "T-1", "2026-03-08 10:30", "100", "مرجع 4111111111111112 داخلي")]
        parsed = parse_txn_rows(self._csv(rows))
        self.assertEqual(parsed[0]["data"]["description"], "مرجع 411111******1112 داخلي")


class PreviewCommitTests(TxnBaseCase):
    def test_preview_creates_previewed_batch(self):
        batch = preview_batch(
            self.engagement,
            self._csv([_row(1, "T-1", "2026-03-08 10:30", "100")]),
            self.head,
        )
        self.assertEqual(batch.state, TxnBatchState.PREVIEWED)
        self.assertEqual(batch.rows_ok, 1)
        self.assertTrue(
            AuditEvent.objects.filter(
                event_code="txn_import_previewed", object_id=str(batch.id)
            ).exists()
        )

    def test_same_file_rejected_idempotent(self):
        rows = [_row(1, "T-1", "2026-03-08 10:30", "100")]
        preview_batch(self.engagement, self._csv(rows), self.head)
        with self.assertRaises(ValidationError):
            preview_batch(self.engagement, self._csv(rows), self.head)

    def test_preview_failure_rolls_back_batch(self):
        rows = [_row(1, "T-1", "2026-03-08 10:30", "100")]
        with mock.patch("apps.txn_analysis.services.record", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaises(RuntimeError):
                preview_batch(self.engagement, self._csv(rows), self.head)
        self.assertEqual(TxnBatch.objects.count(), 0)

    def test_rule_approval_failure_rolls_back_activation(self):
        rule = TxnRule.objects.get(code="amount_threshold")
        with mock.patch("apps.txn_analysis.services.record", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaises(RuntimeError):
                approve_rule(rule, self.supervisor)
        rule.refresh_from_db()
        self.assertFalse(rule.is_enabled)
        self.assertIsNone(rule.approved_by_id)

    def test_commit_creates_records_and_runs_rules(self):
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(2, "T-2", "2026-03-08 11:00", "200"),
        ]
        batch, created, exemptions = self._commit(rows)
        self.assertEqual(created, 2)
        self.assertEqual(batch.state, TxnBatchState.COMMITTED)
        self.assertEqual(TxnRecord.objects.filter(batch=batch).count(), 2)
        self.assertTrue(
            AuditEvent.objects.filter(
                event_code="txn_import_committed", object_id=str(batch.id)
            ).exists()
        )
        del exemptions

    def test_commit_twice_rejected(self):
        rows = [_row(1, "T-1", "2026-03-08 10:30", "100")]
        batch, _, _ = self._commit(rows)
        with self.assertRaises(ValidationError):
            commit_batch(batch, self.head)

    def test_commit_blocked_by_failed_rows(self):
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(2, "", "وقت غير صالح", "ليس رقماً"),
        ]
        batch = preview_batch(self.engagement, self._csv(rows), self.head)
        self.assertEqual(batch.rows_failed, 1)
        with self.assertRaises(ValidationError):
            commit_batch(batch, self.head)

    def test_natural_key_blocks_duplicate_records(self):
        rows = [_row(1, "T-1", "2026-03-08 10:30", "100")]
        batch, _, _ = self._commit(rows)
        record = TxnRecord.objects.get(batch=batch)
        with self.assertRaises(Exception):
            TxnRecord.objects.create(
                batch=batch,
                engagement=self.engagement,
                seq=1,
                reference=record.reference,
                occurred_at=record.occurred_at,
                amount=record.amount,
            )


class RuleLifecycleTests(TxnBaseCase):
    def test_default_rules_shipped_disabled(self):
        for code in ("duplicate_reference", "amount_threshold", "outside_hours", "sequence_gap"):
            rule = TxnRule.objects.get(code=code)
            self.assertFalse(rule.is_enabled)
            self.assertIsNone(rule.approved_by_id)
            self.assertIsNone(rule.created_by_id)

    def test_approve_activates_and_freezes(self):
        rule = TxnRule.objects.get(code="amount_threshold")
        rule.amount_threshold = Decimal("10000")
        rule.save()
        approve_rule(rule, self.supervisor)
        rule.refresh_from_db()
        self.assertTrue(rule.is_enabled)
        self.assertEqual(rule.approved_by_id, self.supervisor.id)
        rule.amount_threshold = Decimal("5")
        with self.assertRaises(ValidationError):
            rule.save()

    def test_approver_cannot_be_creator(self):
        rule = TxnRule.objects.get(code="amount_threshold")
        rule.created_by = self.supervisor
        rule.save()
        with self.assertRaises(ValidationError):
            approve_rule(rule, self.supervisor)

    def test_new_version_from_approved(self):
        rule = TxnRule.objects.get(code="amount_threshold")
        rule.amount_threshold = Decimal("10000")
        rule.save()
        approve_rule(rule, self.supervisor)
        child = new_rule_version(rule, self.auditor)
        self.assertEqual(child.version_no, 2)
        self.assertFalse(child.is_enabled)
        self.assertIsNone(child.approved_by_id)
        self.assertEqual(child.amount_threshold, Decimal("10000"))
        self.assertEqual(child.created_by_id, self.auditor.id)

    def test_new_version_requires_approved_parent(self):
        rule = TxnRule.objects.get(code="sequence_gap")
        with self.assertRaises(ValidationError):
            new_rule_version(rule, self.auditor)

    def test_disable_deactivates(self):
        rule = TxnRule.objects.get(code="sequence_gap")
        approve_rule(rule, self.supervisor)
        disable_rule(rule, self.head)
        rule.refresh_from_db()
        self.assertFalse(rule.is_enabled)


class RuleEngineTests(TxnBaseCase):
    def _enable(self, code, **kwargs):
        rule = TxnRule.objects.get(code=code)
        for key, value in kwargs.items():
            setattr(rule, key, value)
        rule.save()
        approve_rule(rule, self.supervisor)
        return rule

    def test_disabled_rules_produce_nothing(self):
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(2, "T-1", "2026-03-08 10:45", "100"),
        ]
        batch, _, exemptions = self._commit(rows)
        self.assertEqual(exemptions, 0)
        self.assertEqual(SuggestedExemption.objects.filter(batch=batch).count(), 0)

    def test_duplicate_reference(self):
        self._enable("duplicate_reference")
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(2, "T-1", "2026-03-08 11:00", "200"),
        ]
        batch, _, _ = self._commit(rows)
        codes = set(
            SuggestedExemption.objects.filter(batch=batch).values_list("rule_code", flat=True)
        )
        self.assertEqual(codes, {"duplicate_reference"})
        self.assertEqual(
            SuggestedExemption.objects.filter(batch=batch, rule_code="duplicate_reference").count(), 2
        )

    def test_amount_threshold(self):
        self._enable("amount_threshold", amount_threshold=Decimal("500"))
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(2, "T-2", "2026-03-08 11:00", "900"),
        ]
        batch, _, _ = self._commit(rows)
        exemption = SuggestedExemption.objects.get(batch=batch)
        self.assertEqual(exemption.rule_code, "amount_threshold")
        self.assertEqual(exemption.record.reference, "T-2")

    def test_outside_hours_weekend_and_time(self):
        self._enable("outside_hours", business_start="08:00", business_end="17:00")
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(2, "T-2", "2026-03-06 10:30", "100"),
            _row(3, "T-3", "2026-03-09 20:30", "100"),
        ]
        batch, _, _ = self._commit(rows)
        refs = set(
            SuggestedExemption.objects.filter(
                batch=batch, rule_code="outside_hours"
            ).values_list("record__reference", flat=True)
        )
        self.assertEqual(refs, {"T-2", "T-3"})

    def test_sequence_gap(self):
        self._enable("sequence_gap")
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(3, "T-3", "2026-03-08 11:00", "100"),
        ]
        batch, _, _ = self._commit(rows)
        exemption = SuggestedExemption.objects.get(batch=batch, rule_code="sequence_gap")
        self.assertEqual(exemption.record.reference, "T-3")

    def test_exemptions_unique_per_batch_record_rule(self):
        self._enable("duplicate_reference")
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(2, "T-1", "2026-03-08 11:00", "200"),
        ]
        batch, _, _ = self._commit(rows)
        record = TxnRecord.objects.filter(batch=batch, reference="T-1").first()
        with self.assertRaises(Exception):
            SuggestedExemption.objects.create(
                batch=batch,
                record=record,
                rule_code="duplicate_reference",
                rule_version=1,
                detail="نسخة مكررة",
            )


class ExemptionConversionTests(TxnBaseCase):
    def setUp(self):
        super().setUp()
        rule = TxnRule.objects.get(code="amount_threshold")
        rule.amount_threshold = Decimal("500")
        rule.save()
        approve_rule(rule, self.supervisor)
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(2, "T-2", "2026-03-08 11:00", "900"),
        ]
        self.batch, _, _ = self._commit(rows)
        self.exemption = SuggestedExemption.objects.get(batch=self.batch)
        # ع-08: التحويل لفريق المهمة وبتصنيف يُدخله المستخدم صراحة (لا قيم افتراضية)
        from apps.engagements.models import EngagementMember

        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        self.classification = {
            "finding_type": "operating_deficiency",
            "likelihood": "possible",
            "impact": "medium",
            "risk_category": "business_continuity",
            "root_cause_category": RootCauseCategory.objects.get(code="procedures"),
        }

    def test_convert_creates_draft_finding_with_mandatory_root_cause(self):
        finding = convert_exemption(self.exemption, self.auditor, classification=self.classification)
        self.assertEqual(finding.status, Status.DRAFT)
        self.assertIsNotNone(finding.root_cause_category_id)
        self.assertNotEqual(finding.root_cause_category.code, "unclassified")
        self.exemption.refresh_from_db()
        self.assertEqual(self.exemption.converted_finding_id, finding.pk)
        self.assertTrue(
            AuditEvent.objects.filter(
                event_code="txn_exemption_converted", object_id=str(self.exemption.id)
            ).exists()
        )

    def test_convert_twice_rejected(self):
        convert_exemption(self.exemption, self.auditor, classification=self.classification)
        with self.assertRaises(ValidationError):
            convert_exemption(self.exemption, self.auditor, classification=self.classification)

    def test_converted_finding_not_sent_automatically(self):
        finding = convert_exemption(self.exemption, self.auditor, classification=self.classification)
        self.assertEqual(finding.status, Status.DRAFT)
        self.assertIsNone(finding.sent_to_auditee_at)


class TxnViewTests(TxnBaseCase):
    def test_rule_list_requires_finding_write(self):
        _login_client(self.client, "txn_view")
        response = self.client.get(reverse("txn_analysis:rule_list"))
        self.assertEqual(response.status_code, 403)

    def test_rule_list_visible_to_auditor(self):
        _login_client(self.client, "txn_aud")
        response = self.client.get(reverse("txn_analysis:rule_list"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("rule_codes", response.context)
        self.assertContains(response, 'value="duplicate_reference"')

    def test_approve_requires_finding_approve(self):
        rule = TxnRule.objects.get(code="sequence_gap")
        _login_client(self.client, "txn_aud")
        response = self.client.post(
            reverse("txn_analysis:rule_approve", args=[rule.pk]), follow=True
        )
        self.assertEqual(response.status_code, 403)
        rule.refresh_from_db()
        self.assertFalse(rule.is_enabled)

    def test_supervisor_can_approve(self):
        rule = TxnRule.objects.get(code="sequence_gap")
        _login_client(self.client, "txn_sup")
        self.client.post(reverse("txn_analysis:rule_approve", args=[rule.pk]))
        rule.refresh_from_db()
        self.assertTrue(rule.is_enabled)

    def test_import_requires_finding_write(self):
        _login_client(self.client, "txn_view")
        response = self.client.get(reverse("txn_analysis:import_create"))
        self.assertEqual(response.status_code, 403)

    def test_import_preview_then_commit_via_views(self):
        from apps.engagements.models import EngagementMember

        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)  # ع-07: النطاق
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(2, "T-2", "2026-03-08 11:00", "100"),
        ]
        _login_client(self.client, "txn_aud")
        response = self.client.post(
            reverse("txn_analysis:import_create"),
            {"engagement": self.engagement.pk, "txn_file": self._csv(rows)},
            format="multipart",
        )
        batch = TxnBatch.objects.get()
        self.assertRedirects(response, reverse("txn_analysis:batch_detail", args=[batch.pk]))
        response = self.client.get(reverse("txn_analysis:batch_detail", args=[batch.pk]))
        self.assertEqual(response.status_code, 200)
        response = self.client.post(reverse("txn_analysis:batch_commit", args=[batch.pk]))
        self.assertRedirects(response, reverse("txn_analysis:batch_detail", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.state, TxnBatchState.COMMITTED)
        self.assertEqual(TxnRecord.objects.filter(batch=batch).count(), 2)

    def test_auditee_isolated_from_txn(self):
        make_user("txn_auditee", role_code="auditee")
        rows = [_row(1, "T-1", "2026-03-08 10:30", "100")]
        batch, _, _ = self._commit(rows)
        _login_client(self.client, "txn_auditee")
        for url in (
            reverse("txn_analysis:rule_list"),
            reverse("txn_analysis:batch_list"),
            reverse("txn_analysis:batch_detail", args=[batch.pk]),
            reverse("txn_analysis:import_create"),
        ):
            response = self.client.get(url)
            self.assertIn(response.status_code, (302, 403), url)

    def test_engagement_page_links_to_txn_analysis(self):
        _login_client(self.client, "txn_head")
        response = self.client.get(
            reverse("engagements:engagement_detail", args=[self.engagement.pk])
        )
        self.assertContains(
            response, reverse("txn_analysis:import_create")
        )
