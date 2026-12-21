from io import BytesIO
from unittest.mock import patch

import openpyxl

from tests.test_advance_notes import NoteSetup
from tests.test_advances import _login, url


class ReportTests(NoteSetup):
    def test_matrix(self):
        self.entity.name_en = "Example department"
        self.entity.save()
        self.create(number="001")
        self.create(number="002", amount=200, beneficiary="=1+1")
        self.review()
        self.note(text="One")
        self.note(text="Two")
        for number, amount in (("003", 30), ("004", 40)):
            # Historical currency fixture, before IQD-only registration.
            self.create(number=number, amount=amount)
            self.advance.currency = "USD"
            self.advance.save(update_fields=["currency"])
            self.review()
            self.act("settle", settlement_number=number, settled_on="2026/02/04")
            self.act("close")
        _login(self.client, self.head.username)
        self.act("approve_closure")
        self.assertContains(self.client.get(url("advances")), 'class="uas-filters"')
        self.assertContains(self.client.get(url("advances")), "30.000 USD")
        for query, count, sums in [
            ({}, 4, [300, 70]), ({"reviewed": "yes"}, 3, [200, 70]),
            ({"closed": "no"}, 3, [300, 30]),
            ({"reviewed": "yes", "closed": "no"}, 2, [200, 30]),
            ({"note": "draft"}, 1, [200]), ({"number": "002"}, 1, [200]),
            ({"auditor": self.auditor.pk, "entity": self.entity.pk}, 3, [200, 70]),
            ({"review_from": "2026/02/02", "review_to": "2026/02/02"}, 3, [200, 70]),
            ({"paid_from": "2026/02/02"}, 0, []),
        ]:
            r = self.client.get(url("advances"), query)
            self.assertEqual(r.context["page_obj"].paginator.count, count)
            self.assertEqual([row["total"] for row in r.context["totals"]], sums)
        with patch("apps.periodic_review.advance_report.SHEET_LIMIT", 2):
            response = self.client.get("/en" + url("advance_export"), {"page": 2})
        book = openpyxl.load_workbook(BytesIO(b"".join(response.streaming_content)))
        self.assertEqual(len(book.worksheets), 3)
        rows = [row for sheet in book.worksheets[:-1] for row in list(sheet.rows)[1:]]
        self.assertEqual({row[0].value for row in rows}, {"001", "002", "003", "004"})
        self.assertEqual({row[2].value for row in rows}, {"Example department"})
        self.assertFalse(any(c.data_type == "f" for row in rows for c in row))
        self.assertEqual(list(book.worksheets[-1].values)[1:3], [("IQD", 2, 300), ("USD", 2, 70)])
        self.assertInAuditLog("advance_exported")
        self.assertEqual(self.client.get(url("advance_export"), {"entity": "bad"}).status_code, 400)
        for user in (self.viewer, self.auditee):
            _login(self.client, user.username)
            self.assertEqual(self.client.get(url("advance_export")).status_code, 403)


    def test_failed_export_and_filtered_page(self):
        from apps.periodic_review.models import Advance

        a = self.create()
        Advance.objects.bulk_create([
            Advance(number=str(i), year=a.year, entity=a.entity, beneficiary="Example", purpose="Example",
                    amount=2, currency="USD", paid_on=a.paid_on, created_by=a.created_by)
            for i in range(100, 127)
        ])
        params = {"page": 2, "number": "1"}
        page = self.client.get(url("advances"), params).context["page_obj"]
        self.assertEqual(page.number, 2)
        response = self.client.get(url("advance_export"), params)
        book = openpyxl.load_workbook(BytesIO(b"".join(response.streaming_content)))
        rows = list(book.active.values)[1:]
        self.assertEqual(len(rows), page.paginator.count)
        self.assertEqual({row[-1] for row in rows}, {str(item.pk) for item in page.paginator.object_list})
        with patch("apps.periodic_review.advance_report.record", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.client.get(url("advance_export"))
