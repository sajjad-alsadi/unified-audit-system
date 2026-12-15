import hashlib
import io
import os
import shutil
import tempfile

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from apps.auditlog.models import AuditEvent
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.notifications.models import Notification
from apps.responses.models import ResponseAttachment
from apps.workpapers.models import EvidenceFile
from apps.workpapers.models import Workpaper

from tests.base import BaseUserTestCase
from tests.test_responses_models import ResponseLifecycleSetup


def _sha(content):
    return hashlib.sha256(content).hexdigest()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="verify-media-test-"))
class MediaIntegritySetup(ResponseLifecycleSetup):
    def setUp(self):
        super().setUp()
        self.addCleanup(shutil.rmtree, str(settings.MEDIA_ROOT), ignore_errors=True)
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        procedure = WorkProgramProcedure.objects.create(
            work_program=program, sequence=1, description="\u0645\u0631\u0627\u062c\u0639\u0629 \u0645\u0635\u0641\u0648\u0641\u0629 \u0627\u0644\u0635\u0644\u0627\u062d\u064a\u0627\u062a"
        )
        self.workpaper = Workpaper.objects.create(
            procedure=procedure,
            title_ar="\u0627\u062e\u062a\u0628\u0627\u0631 \u0639\u0646\u0627\u0635\u0631 \u0627\u0644\u062a\u062d\u0643\u0645 \u0641\u064a \u0627\u0644\u0648\u0635\u0648\u0644",
            prepared_by=self.auditor,
            created_by=self.auditor,
        )
        finding = self.send_to_auditee(self.create_finding())
        self.response_obj = self.create_response(finding)

    def make_evidence(self, content=b"evidence content"):
        uploaded = SimpleUploadedFile("evidence.txt", content, content_type="text/plain")
        return EvidenceFile.objects.create(
            workpaper=self.workpaper,
            file=uploaded,
            original_filename="evidence.txt",
            content_type="text/plain",
            size_bytes=len(content),
            sha256=_sha(content),
            uploaded_by=self.auditor,
            pan_attestation=True,
        )

    def make_attachment(self, content=b"attachment content"):
        uploaded = SimpleUploadedFile("note.txt", content, content_type="text/plain")
        return ResponseAttachment.objects.create(
            response=self.response_obj,
            file=uploaded,
            original_name="note.txt",
            content_type="text/plain",
            size_bytes=len(content),
            sha256=_sha(content),
            uploaded_by=self.auditee_user(),
        )

    def physical_path(self, field_file):
        return os.path.join(str(settings.MEDIA_ROOT), field_file.name)


def _run():
    buffer = io.StringIO()
    call_command("verify_media_integrity", stdout=buffer)
    return buffer.getvalue()


class VerifyMediaIntegrityTests(MediaIntegritySetup):
    def test_success_reports_counts(self):
        self.make_evidence()
        self.make_attachment()
        out = _run()
        self.assertIn("evidence=1", out)
        self.assertIn("attachments=1", out)
        self.assertIn("OK", out)

    def test_tampered_file_fails_with_path(self):
        evidence = self.make_evidence()
        path = self.physical_path(evidence.file)
        with open(path, "wb") as handle:
            handle.write(b"tampered content")
        with self.assertRaises(CommandError) as ctx:
            _run()
        self.assertIn(evidence.file.name, str(ctx.exception))

    def test_missing_file_fails(self):
        evidence = self.make_evidence()
        os.remove(self.physical_path(evidence.file))
        with self.assertRaises(CommandError) as ctx:
            _run()
        self.assertIn(evidence.file.name, str(ctx.exception))

    def test_tampered_attachment_fails(self):
        attachment = self.make_attachment()
        path = self.physical_path(attachment.file)
        with open(path, "wb") as handle:
            handle.write(b"rewritten bytes")
        with self.assertRaises(CommandError) as ctx:
            _run()
        self.assertIn(attachment.file.name, str(ctx.exception))

    def test_deleted_rows_are_still_verified(self):
        evidence = self.make_evidence()
        EvidenceFile.objects.filter(pk=evidence.pk).update(is_deleted=True)
        os.remove(self.physical_path(evidence.file))
        with self.assertRaises(CommandError):
            _run()

    def test_command_is_read_only(self):
        self.make_evidence()
        self.make_attachment()
        events_before = AuditEvent.objects.count()
        notifications_before = Notification.objects.count()
        evidences_before = EvidenceFile.objects.count()
        attachments_before = ResponseAttachment.objects.count()
        _run()
        self.assertEqual(AuditEvent.objects.count(), events_before)
        self.assertEqual(Notification.objects.count(), notifications_before)
        self.assertEqual(EvidenceFile.objects.count(), evidences_before)
        self.assertEqual(ResponseAttachment.objects.count(), attachments_before)
