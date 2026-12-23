"""قيود السجل وملفاتها باقية ولو أُتلفت بنود مهمتها أو حُذفت المهمة (docs/specs/correspondence.md §14، PRD D11)."""
from django.db.models import ProtectedError
from django.urls import reverse

from apps.correspondence import files, incoming, outgoing
from apps.correspondence.models import Direction, Entry, EntryFile, FileWithdrawal
from apps.correspondence.numbering import set_opening_numbers
from apps.engagements.models import Engagement
from apps.findings.models import Finding
from apps.retention import destruction
from apps.retention.models import DestructionRequest
from apps.workpapers.models import EvidenceFile, Workpaper
from tests.test_correspondence_incoming import IncomingTestCase
from tests.test_correspondence_outgoing import IP, letter_data, other_pdf
from tests.test_correspondence_views import PageMixin
from tests.test_retention_destruction import DestructionSetup


class RegisterRetentionTests(PageMixin, DestructionSetup):
    data = IncomingTestCase.data

    def setUp(self):
        super().setUp()
        set_opening_numbers({Direction.OUTGOING: 0, Direction.INCOMING: 0}, actor=self.head, ip=IP)
        self.engagement = self.make_old_completed_engagement()
        self.received = incoming.register_incoming(
            self.data(engagement=self.engagement), [other_pdf(), other_pdf()], actor=self.head, ip=IP, pan_attestation=True
        )
        incoming.withdraw_file(self.received.files.first().pk, "رُفع بالخطأ", actor=self.head, ip=IP)
        self.letter = self.approved_letter()

    def approved_letter(self):
        entry = outgoing.create_ready(
            letter_data(engagement=self.engagement), other_pdf(), actor=self.auditor, ip=IP, pan_attestation=True
        )
        seen = {"seen_fingerprint": outgoing.content_fingerprint(entry)}
        outgoing.submit(entry.pk, actor=self.auditor, ip=IP, **seen)
        outgoing.approve(entry.pk, actor=self.head, ip=IP, **seen)
        return entry

    def state(self):
        return [list(model.objects.order_by("pk").values()) for model in (Entry, EntryFile, FileWithdrawal)]

    def destroy(self):
        request = destruction.create_batch_request(self.engagement, self.auditor)
        self.assertFalse(request.items.filter(content_type__app_label="correspondence").exists())
        destruction.approve_request(request, self.head)
        with self.captureOnCommitCallbacks(execute=True):
            destruction.execute_request(request, self.supervisor)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.EXECUTED)

    def assertOpensAndLists(self):
        listed = self.get(self.head, "entry_list")
        self.assertEqual(set(listed.context["page_obj"].object_list), {self.received, self.letter})
        for entry in (self.received, self.letter):
            for prefix in ("", "/en"):
                with self.subTest(entry=entry.reference, prefix=prefix):
                    page = self.as_user(self.head).get(prefix + reverse("correspondence:entry_detail", args=[entry.pk]))
                    self.assertContains(page, entry.reference)
            row = files.active_files(entry).get()
            self.assertEqual(self.get(self.head, "file_download", row.pk).status_code, 200)

    def test_engagement_destruction_keeps_register_files(self):
        before = self.state()
        self.destroy()
        for model in (Finding, Workpaper, EvidenceFile):
            self.assertFalse(model.objects.exists())
        self.assertEqual(self.state(), before)
        for row in EntryFile.objects.all():
            files.read_verified(row)
        self.assertOpensAndLists()

    def test_entry_of_destroyed_or_deleted_engagement_still_opens(self):
        self.destroy()
        before = self.state()
        self.engagement.delete()
        self.assertTrue(Engagement.objects.get(pk=self.engagement.pk).is_deleted)
        self.assertEqual(self.state(), before)
        self.assertOpensAndLists()
        # والقيد ما زال يكمل دورته
        self.assertTrue(
            outgoing.attach_signed(
                self.letter.pk, other_pdf("signed.pdf"), actor=self.head, ip=IP, pan_attestation=True, match_attested=True
            )
        )

    def test_engagement_row_cannot_be_removed_from_under_its_entries(self):
        with self.assertRaises(ProtectedError):
            Engagement.objects.filter(pk=self.engagement.pk).delete()
