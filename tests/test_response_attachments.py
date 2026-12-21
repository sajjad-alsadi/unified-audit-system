from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.responses.models import ManagementResponse
from apps.responses.models import ResponseAttachment

from tests.test_responses_views import ResponseCycleSetup
from tests.test_responses_views import _login


PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"0" * 32
TXT_WITH_PAN = b"invoice ref 4111-1111-1111-1111 ok\n"
TXT_CLEAN = b"invoice reference masked 4539-XXXX-XXXX-9021\n"


def _png_file(name="evidence.png", data=PNG_BYTES):
    return SimpleUploadedFile(name, data, content_type="image/png")


class ResponseAttachmentSetup(ResponseCycleSetup):
    def _submitted(self, stance="agree", **extra):
        self._await()
        data = self._respond_data(**extra)
        if stance == "object":
            data = {
                "stance": "object",
                "objection_justification": "المصفوفة مُحدَثة فعلياً وفق محضر لجنة 2026-01.",
            }
        _login(self.client, "auditee1")
        self.client.post(
            reverse("responses:response_create", args=[self.finding.pk]), data
        )
        return ManagementResponse.objects.get(finding=self.finding)

    def _upload(self, response_obj, uploaded_file, username="auditee1"):
        _login(self.client, username)
        return self.client.post(
            reverse("responses:attachment_upload", args=[response_obj.pk]),
            {"file": uploaded_file, "pan_attestation": "on"},
        )

    def _delete(self, attachment, username="auditee1"):
        _login(self.client, username)
        return self.client.post(
            reverse("responses:attachment_delete", args=[attachment.pk])
        )


class ResponseAttachmentUploadTests(ResponseAttachmentSetup):
    def test_upload_png_success_with_metadata(self):
        response_obj = self._submitted()
        response = self._upload(response_obj, _png_file())
        self.assertEqual(response.status_code, 302)
        attachment = ResponseAttachment.objects.get(response=response_obj)
        self.assertEqual(attachment.original_name, "evidence.png")
        self.assertEqual(attachment.size_bytes, len(PNG_BYTES))
        self.assertEqual(attachment.content_type, "image/png")
        self.assertEqual(len(attachment.sha256), 64)
        self.assertEqual(attachment.uploaded_by, self.auditee)
        self.assertFalse(attachment.file.name.endswith("evidence.png"))
        self.assertIn("response_attachments/", attachment.file.name)
        self.assertInAuditLog("response_attachment_uploaded", username="auditee1")

    def test_upload_oversized_file_rejected(self):
        response_obj = self._submitted()
        big = SimpleUploadedFile(
            "big.png", b"\x89PNG\r\n\x1a\n" + b"0" * (10 * 1024 * 1024), content_type="image/png"
        )
        response = self._upload(response_obj, big)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ResponseAttachment.objects.exists())

    def test_upload_disallowed_extension_rejected(self):
        response_obj = self._submitted()
        response = self._upload(
            response_obj,
            SimpleUploadedFile("script.sh", b"#!/bin/sh\n", content_type="text/x-sh"),
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ResponseAttachment.objects.exists())

    def test_upload_content_type_mismatch_rejected(self):
        response_obj = self._submitted()
        response = self._upload(
            response_obj,
            SimpleUploadedFile("fake.png", b"not a png at all", content_type="image/png"),
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ResponseAttachment.objects.exists())

    def test_upload_text_with_pan_rejected(self):
        response_obj = self._submitted()
        response = self._upload(
            response_obj,
            SimpleUploadedFile("notes.txt", TXT_WITH_PAN, content_type="text/plain"),
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ResponseAttachment.objects.exists())

    def test_upload_text_clean_success(self):
        response_obj = self._submitted()
        response = self._upload(
            response_obj,
            SimpleUploadedFile("notes.txt", TXT_CLEAN, content_type="text/plain"),
        )
        self.assertEqual(response.status_code, 302)
        attachment = ResponseAttachment.objects.get(response=response_obj)
        self.assertEqual(attachment.original_name, "notes.txt")

    def test_upload_filename_with_pan_rejected(self):
        response_obj = self._submitted()
        response = self._upload(
            response_obj,
            _png_file(name="4111111111111111.png"),
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ResponseAttachment.objects.exists())

    def test_upload_by_auditor_forbidden(self):
        response_obj = self._submitted()
        response = self._upload(response_obj, _png_file(), username="auditor1")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(ResponseAttachment.objects.exists())

    def test_upload_by_other_entity_auditee_forbidden(self):
        response_obj = self._submitted()
        response = self._upload(response_obj, _png_file(), username="auditee2")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(ResponseAttachment.objects.exists())

    def test_upload_after_review_rejected(self):
        response_obj = self._submitted()
        _login(self.client, "planner")
        self.client.post(
            reverse("responses:response_review", args=[response_obj.pk]),
            {"decision": "accepted", "comment": "مقبول."},
        )
        response = self._upload(response_obj, _png_file())
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ResponseAttachment.objects.exists())

    def test_upload_without_file_rejected(self):
        response_obj = self._submitted()
        _login(self.client, "auditee1")
        response = self.client.post(
            reverse("responses:attachment_upload", args=[response_obj.pk]), {}
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ResponseAttachment.objects.exists())


class ResponseAttachmentDeleteTests(ResponseAttachmentSetup):
    def test_delete_logical_recorded(self):
        response_obj = self._submitted()
        self._upload(response_obj, _png_file())
        attachment = ResponseAttachment.objects.get(response=response_obj)
        response = self._delete(attachment)
        self.assertEqual(response.status_code, 302)
        attachment.refresh_from_db()
        self.assertTrue(attachment.is_deleted)
        self.assertEqual(attachment.deleted_by, self.auditee)
        self.assertIsNotNone(attachment.deleted_at)
        self.assertInAuditLog("response_attachment_deleted", username="auditee1")

    def test_delete_by_auditor_forbidden(self):
        response_obj = self._submitted()
        self._upload(response_obj, _png_file())
        attachment = ResponseAttachment.objects.get(response=response_obj)
        response = self._delete(attachment, username="auditor1")
        self.assertEqual(response.status_code, 403)
        attachment.refresh_from_db()
        self.assertFalse(attachment.is_deleted)

    def test_delete_after_review_rejected(self):
        response_obj = self._submitted()
        self._upload(response_obj, _png_file())
        attachment = ResponseAttachment.objects.get(response=response_obj)
        _login(self.client, "planner")
        self.client.post(
            reverse("responses:response_review", args=[response_obj.pk]),
            {"decision": "accepted", "comment": "مقبول."},
        )
        response = self._delete(attachment)
        self.assertEqual(response.status_code, 302)
        attachment.refresh_from_db()
        self.assertFalse(attachment.is_deleted)


class ResponseDetailAccessTests(ResponseAttachmentSetup):
    def test_response_detail_visible_to_own_auditee(self):
        response_obj = self._submitted()
        _login(self.client, "auditee1")
        response = self.client.get(
            reverse("responses:response_detail", args=[response_obj.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "رفع دليل")
        self.assertContains(response, "خطة المعالجة")

    def test_response_detail_visible_to_supervisor_without_manage(self):
        response_obj = self._submitted()
        _login(self.client, "planner")
        response = self.client.get(
            reverse("responses:response_detail", args=[response_obj.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "رفع دليل")

    def test_response_detail_hidden_from_other_entity_auditee(self):
        response_obj = self._submitted()
        _login(self.client, "auditee2")
        response = self.client.get(
            reverse("responses:response_detail", args=[response_obj.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_finding_detail_links_response_versions(self):
        response_obj = self._submitted()
        _login(self.client, "planner")
        response = self.client.get(
            reverse("findings:finding_detail", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse(
            "responses:response_detail", args=[response_obj.pk]
        ))


class ResponseAttachmentReviewedCopyTests(ResponseAttachmentSetup):
    def _clarified(self):
        response_obj = self._submitted()
        _login(self.client, "planner")
        self.client.post(
            reverse("responses:response_review", args=[response_obj.pk]),
            {"decision": "clarification_requested", "comment": "يلزم استيضاح."},
        )
        response_obj.refresh_from_db()
        return response_obj

    def test_upload_to_reviewed_copy_rejected_even_when_finding_awaiting(self):
        reviewed = self._clarified()
        self.assertEqual(reviewed.review_decision, "clarification_requested")
        response = self._upload(reviewed, _png_file())
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ResponseAttachment.objects.filter(response=reviewed).exists())

    def test_delete_attachment_of_reviewed_copy_rejected(self):
        response_obj = self._submitted()
        self._upload(response_obj, _png_file())
        attachment = ResponseAttachment.objects.get(response=response_obj)
        _login(self.client, "planner")
        self.client.post(
            reverse("responses:response_review", args=[response_obj.pk]),
            {"decision": "clarification_requested", "comment": "يلزم استيضاح."},
        )
        response = self._delete(attachment)
        self.assertEqual(response.status_code, 302)
        attachment.refresh_from_db()
        self.assertFalse(attachment.is_deleted)

    def test_anonymous_upload_redirects_to_login(self):
        response_obj = self._submitted()
        self.client.logout()
        response = self.client.post(
            reverse("responses:attachment_upload", args=[response_obj.pk]),
            {"file": _png_file(), "pan_attestation": "on"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])
        self.assertFalse(ResponseAttachment.objects.exists())


class ResponseAttachmentDownloadTests(ResponseAttachmentSetup):
    def _with_attachment(self):
        response_obj = self._submitted()
        self._upload(response_obj, _png_file())
        return response_obj, ResponseAttachment.objects.get(response=response_obj)

    def test_owner_auditee_can_download(self):
        response_obj, attachment = self._with_attachment()
        _login(self.client, "auditee1")
        response = self.client.get(reverse("responses:attachment_download", args=[attachment.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), PNG_BYTES)
        self.assertInAuditLog("response_attachment_downloaded", username="auditee1")

    def test_auditor_with_visibility_can_download(self):
        response_obj, attachment = self._with_attachment()
        _login(self.client, "auditor1")
        response = self.client.get(reverse("responses:attachment_download", args=[attachment.pk]))
        self.assertEqual(response.status_code, 200)

    def test_other_entity_auditee_cannot_download(self):
        response_obj, attachment = self._with_attachment()
        _login(self.client, "auditee2")
        response = self.client.get(reverse("responses:attachment_download", args=[attachment.pk]))
        self.assertEqual(response.status_code, 403)

    def test_anonymous_download_redirects_to_login(self):
        response_obj, attachment = self._with_attachment()
        self.client.logout()
        response = self.client.get(reverse("responses:attachment_download", args=[attachment.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_archived_attachment_cannot_be_downloaded(self):
        response_obj, attachment = self._with_attachment()
        _login(self.client, "auditee1")
        self._delete(attachment)
        response = self.client.get(reverse("responses:attachment_download", args=[attachment.pk]))
        self.assertEqual(response.status_code, 404)
