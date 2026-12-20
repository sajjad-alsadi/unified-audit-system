from apps.universe.models import AuditableEntity
from tests.base import make_user
from tests.test_advances import AdvanceSetup, _login, url


class NoteSetup(AdvanceSetup):
    def note(self, kind="external", text="Public"):
        self.act("note", kind=kind, text=text)
        return self.advance.notes.get(text=text)

    def note_action(self, note, action, expected=302, **data):
        response = self.client.post(url("note_action", note.pk, action), data)
        self.assertEqual(response.status_code, expected)
        note.refresh_from_db()


class NoteTests(NoteSetup):
    def test_note_without_messages_renders_in_both_languages(self):
        advance = self.create()
        self.note("internal", "Review pending")
        for prefix in ("", "/en"):
            response = self.client.get(prefix + url("advance", advance.pk))
            self.assertContains(response, "Review pending")
            self.assertTemplateUsed(response, "periodic_review/_note.html")

    def test_send_gate(self):
        a = self.create()
        self.note("internal", "Hidden")
        note = self.note()
        self.note_action(note, "approve", 403)
        _login(self.client, self.head.username)
        self.note_action(note, "send", 400)
        self.note_action(self.note(text="Self"), "approve", 403)
        self.note_action(note, "approve")
        _login(self.client, self.auditee.username)
        self.assertNotContains(self.client.get(url("inbox")), "Public")
        self.note_action(note, "reply", 404, text="x")
        _login(self.client, self.head.username)
        self.note_action(note, "send")
        self.note_action(note, "send", 400)
        self.assertContains(self.client.get(url("advance", a.pk)), "Hidden")
        _login(self.client, self.auditee.username)
        for prefix in ("", "/en"):
            r = self.client.get(prefix + url("inbox"))
            self.assertContains(r, "Public")
            for private in ("Private", "Hidden", "Self"):
                self.assertNotContains(r, private)
        other = AuditableEntity.objects.create(name_ar="B", entity_type="department")
        _login(self.client, make_user("client2", "auditee", entity=other).username)
        self.assertNotContains(self.client.get(url("inbox")), "Public")
        self.note_action(note, "reply", 404, text="x")
        _login(self.client, make_user("client3", "auditee").username)
        self.assertEqual(self.client.get(url("inbox")).status_code, 403)
        self.note_action(note, "reply", 403, text="x")
