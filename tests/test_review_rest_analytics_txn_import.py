"""م-48، م-49: استيراد المعاملات لا يعطي 500 لمدخلات شائعة، والمعاملات المكررة تماماً تُكشف وتُعلَّم (PRD M8-04، D-16)."""

from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.txn_analysis.models import SuggestedExemption, TxnBatch, TxnBatchState, TxnRecord, TxnRule
from apps.txn_analysis.services import approve_rule, commit_batch, parse_txn_rows, preview_batch

from tests.test_reports import _login_client
from tests.test_txn_analysis import TxnBaseCase, _row


def _raw_csv(text, encoding, name="txns.csv"):
    return SimpleUploadedFile(name, text.encode(encoding), "text/csv")


class EncodingTests(TxnBaseCase):
    """م-49: CSV بترميز cp1256 (الافتراضي في Excel العربي) يُقرأ بدل خطأ فك الترميز."""

    TEXT = "seq,reference,occurred_at,amount,description\r\n1,T-1,2026-03-08 10:30,100,شراء مستلزمات\r\n"

    def test_cp1256_csv_is_parsed(self):
        parsed = parse_txn_rows(_raw_csv(self.TEXT, "cp1256"))
        self.assertEqual(parsed[0]["errors"], [])
        self.assertEqual(parsed[0]["data"]["description"], "شراء مستلزمات")

    def test_cp1256_arabic_headers_are_recognised(self):
        text = "التسلسل,المرجع,وقت المعاملة,المبلغ,الوصف\r\n1,T-1,2026-03-08 10:30,100,دفعة\r\n"
        parsed = parse_txn_rows(_raw_csv(text, "cp1256"))
        self.assertEqual(parsed[0]["data"]["reference"], "T-1")

    def test_utf8_bom_csv_still_parsed(self):
        parsed = parse_txn_rows(_raw_csv(self.TEXT, "utf-8-sig"))
        self.assertEqual(parsed[0]["data"]["description"], "شراء مستلزمات")

    def test_cp1256_upload_via_view_does_not_500(self):
        from apps.engagements.models import EngagementMember

        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        _login_client(self.client, "txn_aud")
        response = self.client.post(
            reverse("txn_analysis:import_create"),
            {"engagement": str(self.engagement.pk), "txn_file": _raw_csv(self.TEXT, "cp1256")},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(TxnBatch.objects.get().rows_ok, 1)

    def test_truncated_utf16_upload_is_a_clear_error_not_500(self):
        from apps.engagements.models import EngagementMember

        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        _login_client(self.client, "txn_aud")
        response = self.client.post(
            reverse("txn_analysis:import_create"),
            {"engagement": str(self.engagement.pk), "txn_file": SimpleUploadedFile("t.csv", b"\xff\xfeA", "text/csv")},
            headers={"X-UAS-Editor": "1"},
        )
        self.assertEqual(response.json()["error"], "تعذّرت قراءة ملف csv — قد يكون تالفاً أو بصيغة غير مدعومة.")
        self.assertFalse(TxnBatch.objects.exists())


class InvalidValueTests(TxnBaseCase):
    """م-49: nan/inf والأطوال الزائدة والأرقام خارج المدى أخطاء صف مرقّمة لا 500."""

    def _errors(self, row):
        parsed = parse_txn_rows(self._csv([_row(1, "T-0", "2026-03-08 10:00", "1"), row]))
        self.assertEqual(parsed[1]["row_index"], 2)
        return parsed[1]["errors"]

    def test_nan_and_inf_amounts_are_row_errors(self):
        for value in ("nan", "NaN", "inf", "-Infinity", "1e400"):
            with self.subTest(value=value):
                self.assertTrue(self._errors(_row(2, "T-2", "2026-03-08 10:30", value)))

    def test_amount_beyond_field_precision_is_row_error(self):
        self.assertTrue(self._errors(_row(2, "T-2", "2026-03-08 10:30", "1" + "0" * 12)))
        self.assertEqual(self._errors(_row(2, "T-2", "2026-03-08 10:30", "999999999999.99")), [])

    def test_amount_rounded_to_two_places(self):
        parsed = parse_txn_rows(self._csv([_row(1, "T-1", "2026-03-08 10:30", "10.005")]))
        self.assertEqual(Decimal(str(parsed[0]["data"]["amount"])), Decimal("10.01"))

    def test_overlong_reference_is_row_error(self):
        self.assertTrue(self._errors(_row(2, "R" * 201, "2026-03-08 10:30", "5")))

    def test_seq_out_of_range_is_row_error(self):
        for value in ("-1", "99999999999", "1.5"):
            with self.subTest(value=value):
                self.assertTrue(self._errors(_row(value, "T-2", "2026-03-08 10:30", "5")))

    def test_bad_values_never_reach_commit(self):
        batch = preview_batch(
            self.engagement,
            self._csv([_row(1, "T-1", "2026-03-08 10:30", "nan"), _row(2, "R" * 300, "2026-03-08 10:30", "inf")]),
            self.head,
        )
        self.assertEqual(batch.rows_failed, 2)
        self.assertEqual(TxnRecord.objects.count(), 0)


class ExactDuplicateTests(TxnBaseCase):
    """م-48: المعاملات المكررة تماماً تُعلَّم في المعاينة ولا تعطي 500 عند الالتزام."""

    ROWS = [
        _row(1, "T-1", "2026-03-08 10:30", "100"),
        _row(2, "T-1", "2026-03-08 10:30", "100"),
        _row(3, "T-2", "2026-03-08 11:00", "200"),
    ]

    def test_preview_flags_exact_duplicate_row(self):
        batch = preview_batch(self.engagement, self._csv(self.ROWS), self.head)
        rows = batch.parsed_rows
        self.assertEqual(rows[0]["warnings"], [])
        self.assertTrue(rows[1]["warnings"])
        self.assertEqual(rows[1]["errors"], [])
        self.assertEqual(batch.rows_failed, 0)

    def test_commit_with_exact_duplicates_does_not_fail(self):
        batch = preview_batch(self.engagement, self._csv(self.ROWS), self.head)
        created, _exemptions = commit_batch(batch, self.head)
        batch.refresh_from_db()
        self.assertEqual(batch.state, TxnBatchState.COMMITTED)
        self.assertEqual(created, 2)
        self.assertEqual(TxnRecord.objects.filter(batch=batch).count(), 2)

    def test_exact_duplicate_counts_for_duplicate_reference_rule(self):
        rule = TxnRule.objects.get(code="duplicate_reference")
        approve_rule(rule, self.supervisor)
        batch = preview_batch(self.engagement, self._csv(self.ROWS), self.head)
        commit_batch(batch, self.head)
        exemption = SuggestedExemption.objects.get(batch=batch, rule_code="duplicate_reference")
        self.assertEqual(exemption.record.reference, "T-1")
        self.assertIn("2", exemption.detail)

    def test_commit_event_reports_skipped_duplicates(self):
        from apps.auditlog.models import AuditEvent

        batch = preview_batch(self.engagement, self._csv(self.ROWS), self.head)
        commit_batch(batch, self.head)
        event = AuditEvent.objects.get(event_code="txn_import_committed", object_id=str(batch.pk))
        self.assertEqual(event.detail["records_created"], 2)
        self.assertEqual(event.detail["duplicate_rows_skipped"], 1)

    def test_rows_already_imported_in_earlier_batch_are_flagged_and_skipped(self):
        self._commit([_row(1, "T-1", "2026-03-08 10:30", "100")], name="first.csv")
        batch = preview_batch(
            self.engagement,
            self._csv([_row(1, "T-1", "2026-03-08 10:30", "100"), _row(2, "T-9", "2026-03-08 12:00", "50")], name="second.csv"),
            self.head,
        )
        self.assertTrue(batch.parsed_rows[0]["warnings"])
        self.assertEqual(batch.parsed_rows[1]["warnings"], [])
        created, _ = commit_batch(batch, self.head)
        self.assertEqual(created, 1)
        self.assertEqual(TxnRecord.objects.count(), 2)

    def test_batch_detail_shows_duplicate_rows(self):
        from apps.engagements.models import EngagementMember

        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        batch = preview_batch(self.engagement, self._csv(self.ROWS), self.head)
        _login_client(self.client, "txn_aud")
        response = self.client.get(reverse("txn_analysis:batch_detail", args=[batch.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["row_index"] for row in response.context["warning_rows"]], [2])
