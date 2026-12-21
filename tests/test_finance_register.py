from io import BytesIO

from openpyxl import load_workbook

from apps.periodic_review.models import TRANSACTIONS, Advance, PeriodicReview, TransactionType
from tests.test_advances import AdvanceSetup, url
from tests.test_periodic_review import _login


class RegisterTests(AdvanceSetup):
    def test_editor_partial_errors_and_saved_response(self):
        headers = {"HTTP_X_UAS_EDITOR": "1"}
        path = url("transactions") + "?add=" + next(iter(TRANSACTIONS))
        for verb in (self.client.get, self.client.post):
            response = verb(path, **headers)
            self.assertContains(response, "data-editor-content")
            self.assertNotContains(response, "<html")
            self.assertContains(response, "csrfmiddlewaretoken")
        data = self.create_payload(reference="dialog01", amount_iqd="15")
        data.pop("transaction_type")
        self.assertEqual(self.client.post(path, data, **headers).json()["saved"], url("transactions"))

    def test_categories_partition_history_and_exports(self):
        rows = [self.create_review(transaction_type=t, title=t.value) for t in TransactionType]
        seen = []
        for name, count in (("list", 3), ("legacy", 2), ("entries", 1), ("transactions", 7)):
            response = self.client.get(url(name))
            items = list(response.context["page_obj"])
            self.assertEqual(len(items), count)
            seen.extend(items)
            export = self.client.get(url("export" if name == "list" else name + "_export"))
            sheet = load_workbook(BytesIO(b"".join(export.streaming_content))).active
            self.assertEqual(sheet.max_row, count + 1)
            self.assertCountEqual([r[1] for r in list(sheet.values)[1:]],
                                  [str(x.get_transaction_type_display()) for x in items])
        self.assertCountEqual(seen, rows)
        self.assertFalse(Advance.objects.exists())

    def test_advance_modal_and_currency(self):
        path = url("advance_create") + "?number=absent"
        response = self.client.get(path)
        self.assertContains(response, "<dialog")
        self.assertNotContains(response, 'name="currency"')
        self.assertContains(response, "السلف والمعاملات المالية")
        self.assertContains(self.client.post(path, self.data | {"currency": "USD"}), "<dialog")
        self.assertFalse(Advance.objects.exists())
        self.data.pop("currency")
        response = self.client.post(path, self.data | {"from_register": "1"}, follow=True)
        advance = Advance.objects.get()
        self.assertEqual(advance.currency, "IQD")
        self.assertContains(response, url("advance", advance.pk))
        self.assertEqual(response.request["QUERY_STRING"], "number=absent")

    def test_block_cross_register_writes_and_hidden_legacy(self):
        for t in list(TransactionType)[3:]:
            self.client.post(url("create"), self.create_payload(transaction_type=t))
        self.assertFalse(PeriodicReview.objects.exists())
        row = self.create_review(transaction_type="loan_launch")
        self.client.post(url("edit", row.pk), self.create_payload(transaction_type="policy"))
        row.refresh_from_db()
        self.assertEqual(row.transaction_type, "loan_launch")
        for user in (self.viewer, self.auditee):
            _login(self.client, user.username)
            for name in ("entries", "transactions", "legacy", "legacy_export", "transactions_export"):
                self.assertIn(self.client.get(url(name)).status_code, (403, 404))
            self.assertIn(self.client.get(url("edit", row.pk)).status_code, (403, 404))

    def test_entry_uniqueness_search_and_old_edit(self):
        data = self.create_payload(title="test", reference="ref1", entry_year=2026, amount_iqd="22")
        data.pop("transaction_type")
        path = url("entries") + "?add=accounting_entries"
        self.assertEqual(self.client.post(path, data).status_code, 302)
        self.assertContains(self.client.post(path, data), "<dialog")
        self.assertEqual(PeriodicReview.objects.count(), 1)
        self.assertEqual(PeriodicReview.objects.get().amount_iqd, 22)
        self.assertNotContains(self.client.get(url("entries"), {"q": "other"}), "ref1")
        old = self.create_review(transaction_type="receipts")
        data.pop("amount_iqd")
        data.pop("entry_year")
        self.assertEqual(self.client.post(url("edit", old.pk), data).status_code, 302)
        old.refresh_from_db()
        self.assertIsNone(old.amount_iqd)
        self.assertEqual(old.reference, "ref1")
        self.assertEqual(PeriodicReview.objects.count(), 2)

    def test_navigation_and_restricted_indicators(self):
        self.create_review(transaction_type="policy")
        self.create_review(transaction_type="receipts")
        for user, allowed in ((self.auditor, True), (self.head, True), (self.supervisor, True),
                              (self.viewer, False), (self.sysadmin, False), (self.auditee, False)):
            if user != self.auditor:
                _login(self.client, user.username)
            page = self.client.get(url("entries"))
            if not allowed:
                self.assertEqual(page.status_code, 403)
            else:
                nav = page.context["nav_state"]
                keys = [x["key"] for group in nav["groups"] for x in group["items"]]
                self.assertEqual(keys[keys.index("periodic_review") + 1], "advances")
                self.assertEqual(nav["current_key"], "advances")
                self.assertTrue(nav["more_current"])
            if allowed or user == self.viewer:
                from django.urls import reverse
                dashboard = self.client.get(reverse("reports:kpi_dashboard"), {"year": "2026"})
                self.assertEqual(dashboard.context["periodic_summary"]["total"], 2 if allowed else 1)

    def test_named_actions_and_financial_edit(self):
        from apps.periodic_review.models import TRANSACTIONS
        for kind in TRANSACTIONS:
            path = url("transactions") + "?add=" + kind
            response = self.client.get(path)
            self.assertContains(response, "<dialog")
            self.assertNotIn("transaction_type", response.context["form"].fields)
            data = self.create_payload(reference=kind, amount_iqd="15")
            data.pop("transaction_type")
            self.assertEqual(self.client.post(path, data).status_code, 302)
            row = PeriodicReview.objects.get(transaction_type=kind)
            response = self.client.get(url("edit", row.pk))
            self.assertEqual(response.context["nav_state"]["current_key"], "advances")
        self.assertEqual(PeriodicReview.objects.count(), 7)
        self.assertEqual(self.client.get(url("advances")).context["page_obj"].paginator.count, 0)
        self.assertContains(self.client.get("/en/periodic-review/advances/new/"), "Amount in Iraqi dinars")

    def test_financial_edit_preserves_supervision_and_audit(self):
        from apps.auditlog.models import AuditEvent
        from tests.base import make_user

        row = self.create_review(transaction_type="receipts", result="violation", finding=self.finding)
        path = url("edit", row.pk)
        data = self.create_payload(transaction_type="receipts", amount_iqd="150", reference="TX-1")
        self.assertContains(self.client.post(path, data), "<dialog")
        row.refresh_from_db()
        self.assertEqual(row.finding, self.finding)
        outsider = make_user("another", "auditor")
        _login(self.client, outsider.username)
        self.assertEqual(self.client.post(path, data).status_code, 403)
        _login(self.client, self.supervisor.username)
        self.assertRedirects(self.client.post(path, data), url("transactions"))
        event = AuditEvent.objects.get(event_code="periodic_review_updated")
        self.assertEqual(event.detail["changes"]["amount_iqd"], ["", "150"])
        self.assertEqual(event.detail["changes"]["finding"], [str(self.finding.pk), ""])

    def test_failed_financial_audit_rolls_back(self):
        from unittest.mock import patch

        data = self.create_payload(transaction_type="receipts", amount_iqd="150", reference="TX-1")
        with patch("apps.periodic_review.views.record", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.client.post(url("transactions") + "?add=receipts", data)
        self.assertFalse(PeriodicReview.objects.exists())
