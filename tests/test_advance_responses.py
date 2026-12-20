from django.utils import timezone

from tests.test_advance_notes import NoteSetup
from tests.test_advances import _login, url


class ReplyTests(NoteSetup):
    def test_round_trip(self):
        self.create()
        note = self.note()
        self.review()
        self.act("settle", settlement_number="S1", settled_on="2026/02/03")
        _login(self.client, self.head.username)
        self.note_action(note, "approve")
        self.note_action(note, "send")
        self.note_action(note, "accept", 400)
        for text in ["First reply", "Second reply"]:
            _login(self.client, self.auditee.username)
            self.note_action(note, "reply", text=text)
            self.note_action(note, "reply", 400, text=text)
            _login(self.client, self.auditor.username)
            self.act("close", 400)
            if text.startswith("First"):
                self.note_action(note, "request", text="More")
            else:
                self.note_action(note, "accept")
        self.act("close")
        _login(self.client, self.supervisor.username)
        self.act("approve_closure")
        _login(self.client, self.auditee.username)
        self.note_action(note, "reply", 400, text="late")
        r = self.client.get(url("inbox"))
        for text in ("First reply", "Second reply", "More"):
            self.assertContains(r, text)
        timestamp = timezone.localtime(note.messages.first().created_at).strftime("%Y/%m/%d %H:%M")
        for prefix in ("", "/en"):
            self.assertContains(self.client.get(prefix + url("inbox")), f"<bdi>{timestamp}</bdi>")
        self.assertInAuditLog("advance_accept")
        self.assertEqual(note.status, "accepted")
