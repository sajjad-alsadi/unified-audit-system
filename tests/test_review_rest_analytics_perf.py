"""م-51: قوائم التحليلات مرقّمة ولا تحمّل parsed_rows، والالتزام يقلّص parsed_rows، ومصفوفة المهمة بلا N+1 (PRD M8)."""

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.engagements.models import EngagementMember
from apps.rcm import services as rcm_services
from apps.rcm.models import EngagementControl
from apps.txn_analysis.models import TxnBatch
from apps.txn_analysis.services import commit_batch, preview_batch

from tests.test_rcm import RcmBaseCase
from tests.test_reports import _login_client
from tests.test_txn_analysis import TxnBaseCase, _row


class TxnBatchListTests(TxnBaseCase):
    def setUp(self):
        super().setUp()
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)

    def test_batch_list_defers_parsed_rows_and_paginates(self):
        for index in range(27):
            preview_batch(
                self.engagement,
                self._csv([_row(1, f"T-{index}", "2026-03-08 10:30", "5")], name=f"f{index}.csv"),
                self.head,
            )
        _login_client(self.client, "txn_aud")
        response = self.client.get(reverse("txn_analysis:batch_list"))
        self.assertEqual(response.status_code, 200)
        page = response.context["page_obj"]
        self.assertEqual(page.paginator.count, 27)
        self.assertEqual(len(page.object_list), 25)
        self.assertTrue(all("parsed_rows" in batch.get_deferred_fields() for batch in page.object_list))
        second = self.client.get(reverse("txn_analysis:batch_list"), {"page": 2})
        self.assertEqual(len(second.context["page_obj"].object_list), 2)


class TxnCommitTrimTests(TxnBaseCase):
    def test_commit_keeps_only_warning_rows_in_parsed_rows(self):
        rows = [
            _row(1, "T-1", "2026-03-08 10:30", "100"),
            _row(2, "T-1", "2026-03-08 10:30", "100"),
            _row(3, "T-2", "2026-03-08 11:00", "200"),
        ]
        batch = preview_batch(self.engagement, self._csv(rows), self.head)
        commit_batch(batch, self.head)
        batch = TxnBatch.objects.get(pk=batch.pk)
        self.assertEqual([row["row_index"] for row in batch.parsed_rows], [2])
        self.assertEqual(batch.rows_total, 3)


class SamplingListTests(TxnBaseCase):
    def test_run_list_paginates_and_rejects_bad_engagement_param(self):
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        _login_client(self.client, "txn_aud")
        response = self.client.get(reverse("sampling:run_list"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue("page_obj" in response.context)
        bad = self.client.get(reverse("sampling:run_list"), {"engagement": "not-a-uuid"})
        self.assertEqual(bad.status_code, 200)
        self.assertEqual(bad.context["page_obj"].paginator.count, 0)


class EngagementRcmQueryTests(RcmBaseCase):
    def setUp(self):
        super().setUp()
        self._approve()
        rcm_services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        self.control = EngagementControl.objects.get(engagement=self.engagement)
        _login_client(self.client, "rcm_head")

    def _queries(self):
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(reverse("rcm:engagement_rcm", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 200)
        return len(ctx.captured_queries)

    def test_linked_findings_do_not_add_queries_per_link(self):
        rcm_services.link_finding(self.auditor, self._make_finding(finding_number=1), self.control)
        baseline = self._queries()
        for number in (2, 3, 4):
            rcm_services.link_finding(self.auditor, self._make_finding(finding_number=number), self.control)
        self.assertEqual(self._queries(), baseline)

    def test_template_list_and_failure_report_paginate(self):
        for name in ("rcm:template_list", "rcm:failure_report"):
            with self.subTest(view=name):
                self.assertTrue("page_obj" in self.client.get(reverse(name)).context, name)
