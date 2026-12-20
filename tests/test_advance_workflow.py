from unittest.mock import patch

from django.test import Client

from apps.auditlog.labels import EVENT_LABELS
from tests.test_advance_notes import NoteSetup
from tests.test_advances import _login, url


class EnglishClient(Client):
    def generic(self, method, path, *args, **kwargs):
        if not path.startswith("/en/"):
            path = "/en" + path
        return super().generic(method, path, *args, **kwargs)


class AdvanceWorkflowTests(NoteSetup):
    client_class = EnglishClient

    def assert_atomic(self, operation, *args, **kwargs):
        with patch("apps.periodic_review.advances.record", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            operation(*args, **kwargs)
        operation(*args, **kwargs)

    def test_english_workflow_and_rollback(self):
        self.assertContains(self.client.get(url("advances")), "Advance register")
        self.create()
        self.assert_atomic(self.review)
        self.assert_atomic(self.act, "settle", settlement_number="S", settled_on="2026/02/03")
        self.assert_atomic(self.act, "note", text="Explain", kind="external")
        note = self.advance.notes.get()
        _login(self.client, self.head.username)
        self.assert_atomic(self.note_action, note, "approve")
        self.assert_atomic(self.note_action, note, "send")
        _login(self.client, self.auditee.username)
        self.assertContains(self.client.get(url("inbox")), "Send reply")
        self.assert_atomic(self.note_action, note, "reply", text="Reply")
        _login(self.client, self.auditor.username)
        self.assert_atomic(self.note_action, note, "request", text="Details")
        _login(self.client, self.auditee.username)
        self.assert_atomic(self.note_action, note, "reply", text="Details supplied")
        self.assertEqual(note.messages.count(), 3)
        _login(self.client, self.auditor.username)
        self.assert_atomic(self.note_action, note, "accept")
        self.assert_atomic(self.act, "close")
        _login(self.client, self.head.username)
        self.assert_atomic(self.act, "approve_closure")
        self.assertContains(self.client.get(url("advance", self.advance.pk)), "Details supplied")
        for action in ("created", "review", "settle", "note", "approve", "send", "reply",
                       "request", "accept", "close", "approve_closure"):
            self.assertIn("advance_" + action, EVENT_LABELS)
            self.assertInAuditLog("advance_" + action)
