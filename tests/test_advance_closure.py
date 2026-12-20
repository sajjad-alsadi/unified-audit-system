from unittest.mock import patch

from tests.test_advance_notes import NoteSetup
from tests.test_advances import _login


class ClosureTests(NoteSetup):
    def settle(self, status=302, **extra):
        self.act("settle", status, settlement_number="002", settled_on="2026/02/03", **extra)

    def test_closed_once(self):
        a = self.create()
        self.act("close", 400)
        self.review()
        self.act("close", 400)
        self.settle(400, amount="1")
        self.settle()
        self.settle(400)
        self.note("internal")
        _login(self.client, self.head.username)
        self.act("close")
        self.assertIsNone(a.approved_by_id)
        self.act("close", 400)
        self.act("approve_closure", 403)
        _login(self.client, self.supervisor.username)
        with patch("apps.periodic_review.advances.record", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.act("approve_closure")
        a.refresh_from_db()
        self.assertIsNone(a.approved_by_id)
        self.act("approve_closure")
        self.assertEqual(a.approved_by, self.supervisor)
        self.assertEqual(a.requested_by, self.head)
        self.assertEqual(a.reviewed_on.isoformat(), "2026-02-02")
        self.act("approve_closure", 400)
        self.act("note", 400, kind="external", text="late")

    def test_pending_recheck(self):
        self.create()
        self.settle()
        self.act("close", 400)
        self.review()
        self.act("close")
        self.note()
        _login(self.client, self.head.username)
        self.act("approve_closure", 400)

    def test_draft_blocks_request(self):
        self.create()
        self.review()
        self.settle()
        self.note("violation")
        self.act("close", 400)
