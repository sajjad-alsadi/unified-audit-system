"""معاينة المستندات المرفوعة داخل النظام (tasks/plan-document-preview.md؛ قرارات المالك: نافذة داخلية، أدلة + مرفقات ردود، DOCX/XLSX تنزيل فقط).

الضوابط الأمنية المختبَرة: تطابق الرؤية مع التنزيل لكل دور (من لا يُنزِّل لا يُعاين)، ونوع المحتوى من خريطة ثابتة لا من المرفوع،
والترويسات (nosniff وno-store وinline وSAMEORIGIN وframe-ancestors لاستجابة المعاينة وحدها)، وحدث تدقيق لكل معاينة بالفشل المغلق، وسقف الحجم.
"""
import io
from unittest import mock

import pikepdf
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.core.preview import PREVIEW_TEXT_LIMIT, preview_kind
from apps.responses.models import ResponseAttachment
from apps.workpapers.models import EvidenceFile

from tests.test_response_attachments import PNG_BYTES, ResponseAttachmentSetup
from tests.test_responses_views import _login as _login_response
from tests.test_workpapers_evidence_views import EvidenceViewTests, _real_docx_bytes, _real_pdf_bytes


def _only_helpers(base):
    """يمنع إعادة تشغيل اختبارات الصنف الأب في الصنف الابن (نحتاج تركيباته ومساعداته فقط)."""
    return {name: None for name in dir(base) if name.startswith("test_")}


class PreviewKindTests(SimpleTestCase):
    def test_kinds_by_extension_and_size(self):
        for name, kind in (("a.pdf", "pdf"), ("A.PNG", "image"), ("x.jpg", "image"), ("x.JPEG", "image"), ("n.txt", "text"), ("d.csv", "text")):
            with self.subTest(name=name):
                self.assertEqual(preview_kind(name, 1024), kind)

    def test_no_preview_for_office_files_unknown_types_or_oversize(self):
        for name in ("a.docx", "b.xlsx", "c.exe", "noext", "x.svg", "x.html"):
            with self.subTest(name=name):
                self.assertEqual(preview_kind(name, 10), "")
        self.assertEqual(preview_kind("big.pdf", 25 * 1024 * 1024 + 1), "")
        with override_settings(PREVIEW_MAX_BYTES=100):
            self.assertEqual(preview_kind("a.pdf", 101), "")
            self.assertEqual(preview_kind("a.pdf", 100), "pdf")


class EvidencePreviewTests(EvidenceViewTests):
    locals().update(_only_helpers(EvidenceViewTests))

    def _preview_url(self, evidence):
        return reverse("workpapers:evidence_preview", args=[self.workpaper.pk, evidence.pk])

    def _evidence(self, name="txt.txt", **kw):
        self._upload(name, **kw)
        return EvidenceFile.objects.filter(workpaper=self.workpaper).latest("uploaded_at")

    def test_every_viewer_that_can_download_can_preview_and_nobody_else(self):
        evidence = self._evidence("png.png")
        for username in ("chief", "planner", "planner2", "auditor1", "auditor2", "auditor3", "watcher", "sysadmin1", "auditee1"):
            with self.subTest(user=username):
                _login_for = __import__("tests.test_workpapers_evidence_views", fromlist=["_login"])._login
                _login_for(self.client, username)
                download = self.client.get(self._download_url(evidence)).status_code
                preview = self.client.get(self._preview_url(evidence)).status_code
                self.assertEqual(preview, download, f"المعاينة تختلف عن التنزيل للمستخدم {username}")

    def test_headers_for_each_previewable_type(self):
        expected = {
            "pdf.pdf": "application/pdf",
            "png.png": "image/png",
            "jpg.jpg": "image/jpeg",
            "jpeg.jpeg": "image/jpeg",
            "txt.txt": "text/plain; charset=utf-8",
            "csv.csv": "text/plain; charset=utf-8",
        }
        for name, ctype in expected.items():
            with self.subTest(name=name):
                evidence = self._evidence(name)
                response = self.client.get(self._preview_url(evidence))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], ctype)
                self.assertEqual(response["X-Content-Type-Options"], "nosniff")
                self.assertIn("no-store", response["Cache-Control"])
                self.assertTrue(response["Content-Disposition"].startswith("inline"))
                self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")
                self.assertIn("frame-ancestors 'self'", response["Content-Security-Policy"])

    def test_script_active_content_is_not_served_as_html(self):
        payload = b"<html><body><script>alert(document.cookie)</script></body></html>"
        evidence = self._evidence("txt.txt", content=payload, filename="note.txt")
        response = self.client.get(self._preview_url(evidence))
        self.assertEqual(response["Content-Type"], "text/plain; charset=utf-8")
        self.assertNotIn("html", response["Content-Type"])
        self.assertIn("sandbox", response["Content-Security-Policy"])
        self.assertIn("default-src 'none'", response["Content-Security-Policy"])

    def test_stored_content_type_is_ignored(self):
        """نوع المحتوى من امتداد اسم الملف عبر خريطة ثابتة، لا من الحقل المحفوظ ولا ما أرسله المرفوع."""
        evidence = self._evidence("txt.txt", filename="note.txt")
        EvidenceFile.objects.filter(pk=evidence.pk).update(content_type="text/html")
        response = self.client.get(self._preview_url(evidence))
        self.assertEqual(response["Content-Type"], "text/plain; charset=utf-8")

    def test_page_responses_keep_deny_framing(self):
        self._evidence("png.png")
        page = self.client.get(reverse("workpapers:workpaper_detail", args=[self.workpaper.pk]))
        self.assertEqual(page["X-Frame-Options"], "DENY")

    def test_office_files_have_no_preview(self):
        for name in ("docx.docx", "xlsx.xlsx"):
            with self.subTest(name=name):
                evidence = self._evidence(name)
                response = self.client.get(self._preview_url(evidence))
                self.assertEqual(response.status_code, 415)
                self.assertFalse(AuditEvent.objects.filter(event_code="evidence_previewed", object_id=str(evidence.id)).exists())

    def test_long_text_is_truncated_with_a_notice(self):
        content = b"x" * (PREVIEW_TEXT_LIMIT + 5000)
        evidence = self._evidence("txt.txt", content=content, filename="long.txt")
        body = self.client.get(self._preview_url(evidence)).content
        self.assertLessEqual(len(body), PREVIEW_TEXT_LIMIT + 400)
        self.assertGreater(len(body), PREVIEW_TEXT_LIMIT)
        self.assertIn("نزِّل الملف", body.decode("utf-8"))

    def test_utf16_text_is_decoded_like_the_upload_path(self):
        """ملاحظة Codex: ملف TXT/CSV بترميز UTF-16 (بـBOM) يعالجه مسار الرفع، فيجب أن يظهر نصه سليماً في المعاينة."""
        text = "نص عربي للمعاينة\nsecond line"
        evidence = self._evidence("txt.txt", content=text.encode("utf-16"), filename="u16.txt")
        body = self.client.get(self._preview_url(evidence)).content.decode("utf-8")
        self.assertIn("نص عربي للمعاينة", body)
        self.assertNotIn("\x00", body)

    def test_truncation_in_the_middle_of_a_multibyte_char_keeps_the_rest_readable(self):
        """ملاحظة Codex: حدّ 256KB قد يقطع حرف UTF-8 متعدد البايتات؛ يجب ألا يُعاد تفسير المقطع كله بترميز بديل."""
        content = ("a" + "ع" * 200000).encode("utf-8")
        self.assertEqual(PREVIEW_TEXT_LIMIT % 2, 0)  # القطع يقع داخل حرف (الحدود عند الأوتاد الفردية)
        evidence = self._evidence("txt.txt", content=content, filename="cut.txt")
        body = self.client.get(self._preview_url(evidence)).content.decode("utf-8")
        self.assertIn("ععععععع", body)
        self.assertNotIn("\u00d8", body, "ظهر تشويه (mojibake) بعد إعادة تفسير المقطع")
        self.assertIn("نزِّل الملف", body)

    def test_size_cap_turns_the_preview_off(self):
        evidence = self._evidence("png.png")
        with override_settings(PREVIEW_MAX_BYTES=4):
            self.assertEqual(self.client.get(self._preview_url(evidence)).status_code, 415)

    def test_preview_is_audited_with_context_and_fails_closed(self):
        evidence = self._evidence("pdf.pdf", content=_real_pdf_bytes())
        self.client.get(self._preview_url(evidence))
        event = AuditEvent.objects.filter(event_code="evidence_previewed").latest("occurred_at") if hasattr(AuditEvent, "occurred_at") else AuditEvent.objects.filter(event_code="evidence_previewed").first()
        self.assertEqual(event.object_id, str(evidence.id))
        self.assertEqual(event.detail.get("original_filename"), "pdf.pdf")
        self.assertEqual(event.detail.get("sha256"), evidence.sha256)
        with mock.patch("apps.workpapers.views.record", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                self.client.get(self._preview_url(evidence))

    def test_denied_unknown_and_withdrawn_are_not_recorded(self):
        evidence = self._evidence("png.png")
        from tests.test_workpapers_evidence_views import _login

        for username in ("watcher", "sysadmin1", "auditee1", "auditor3"):
            _login(self.client, username)
            self.assertIn(self.client.get(self._preview_url(evidence)).status_code, {403, 404})
        _login(self.client, "auditor1")
        unknown = reverse("workpapers:evidence_preview", args=[self.workpaper.pk, "11111111-1111-4111-8111-111111111111"])
        self.assertEqual(self.client.get(unknown).status_code, 404)
        EvidenceFile.objects.filter(pk=evidence.pk).update(is_deleted=True)
        self.assertEqual(self.client.get(self._preview_url(evidence)).status_code, 404)
        self.assertFalse(AuditEvent.objects.filter(event_code="evidence_previewed").exists())

    def test_workpaper_page_offers_preview_only_for_previewable_files(self):
        pdf = self._evidence("pdf.pdf", filename="تقرير.pdf")
        docx = self._evidence("docx.docx", filename="محضر.docx")
        html = self.client.get(reverse("workpapers:workpaper_detail", args=[self.workpaper.pk])).content.decode()
        self.assertIn(f'data-preview-url="{self._preview_url(pdf)}"', html)
        self.assertNotIn(self._preview_url(docx), html)
        self.assertIn(self._download_url(docx), html, "التنزيل يبقى متاحاً لكل الأنواع")


class ResponseAttachmentPreviewTests(ResponseAttachmentSetup):
    def _with_attachment(self, name="evidence.png", data=PNG_BYTES, ctype="image/png"):
        response_obj = self._submitted()
        self._upload(response_obj, SimpleUploadedFile(name, data, content_type=ctype))
        return response_obj, ResponseAttachment.objects.get(response=response_obj)

    def _url(self, attachment):
        return reverse("responses:attachment_preview", args=[attachment.pk])

    def test_visibility_matches_download_for_every_role(self):
        _, attachment = self._with_attachment()
        for username in ("auditee1", "auditee2", "auditor1", "head1", "viewer1", "sysadmin1"):
            if not self._user_exists(username):
                continue
            with self.subTest(user=username):
                _login_response(self.client, username)
                download = self.client.get(reverse("responses:attachment_download", args=[attachment.pk])).status_code
                preview = self.client.get(self._url(attachment)).status_code
                self.assertEqual(preview, download, f"المعاينة تختلف عن التنزيل للمستخدم {username}")

    def _user_exists(self, username):
        from apps.accounts.models import User

        return User.objects.filter(username=username).exists()

    def test_owner_preview_has_hardened_headers_and_is_audited(self):
        _, attachment = self._with_attachment()
        _login_response(self.client, "auditee1")
        response = self.client.get(self._url(attachment))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertTrue(response["Content-Disposition"].startswith("inline"))
        self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn("frame-ancestors 'self'", response["Content-Security-Policy"])
        self.assertInAuditLog("response_attachment_previewed", username="auditee1")

    def test_other_entity_anonymous_and_archived_are_refused_without_audit(self):
        _, attachment = self._with_attachment()
        _login_response(self.client, "auditee2")
        self.assertEqual(self.client.get(self._url(attachment)).status_code, 403)
        self.client.logout()
        anonymous = self.client.get(self._url(attachment))
        self.assertEqual(anonymous.status_code, 302)
        self.assertIn("/login/", anonymous["Location"])
        self._delete(attachment)
        _login_response(self.client, "auditee1")
        self.assertEqual(self.client.get(self._url(attachment)).status_code, 404)
        self.assertFalse(AuditEvent.objects.filter(event_code="response_attachment_previewed").exists())

    def test_fails_closed_when_the_audit_record_fails(self):
        _, attachment = self._with_attachment()
        _login_response(self.client, "auditee1")
        with mock.patch("apps.responses.views.record", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                self.client.get(self._url(attachment))

    def test_the_response_page_offers_a_preview_button(self):
        response_obj, attachment = self._with_attachment()
        _login_response(self.client, "auditee1")
        html = self.client.get(reverse("responses:response_detail", args=[response_obj.pk])).content.decode()
        self.assertIn(f'data-preview-url="{self._url(attachment)}"', html)

    def test_event_labels_exist(self):
        from apps.auditlog.labels import event_label

        for code in ("evidence_previewed", "response_attachment_previewed"):
            self.assertNotEqual(str(event_label(code)), code)
