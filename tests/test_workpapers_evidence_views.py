import hashlib
import io
import shutil
import tempfile
import zipfile

import openpyxl
import pikepdf

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.engagements.models import next_sequence
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.universe.models import AuditableEntity
from apps.workpapers.evidence import MAX_FILE_SIZE_BYTES
from apps.workpapers.models import EvidenceFile
from apps.workpapers.models import Status
from apps.workpapers.models import Workpaper

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


def _real_pdf_bytes():
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(612, 792))
    buffer = io.BytesIO()
    pdf.save(buffer)
    return buffer.getvalue()


def _real_docx_bytes():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>",
        )
        archive.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>نتائج فحص عينة الأدلة</w:t></w:r></w:p></w:body></w:document>",
        )
    return buffer.getvalue()


def _real_xlsx_bytes():
    workbook = openpyxl.Workbook()
    workbook.active["A1"] = "نتيجة فحص عينة الأدلة"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _sample_files():
    return {
        "pdf.pdf": (_real_pdf_bytes(), "application/pdf"),
        "png.png": (b"\x89PNG\r\n\x1a\n" + b"data", "image/png"),
        "jpg.jpg": (b"\xff\xd8\xff\xe0" + b"data", "image/jpeg"),
        "jpeg.jpeg": (b"\xff\xd8\xff\xe0" + b"data", "image/jpeg"),
        "docx.docx": (_real_docx_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        "xlsx.xlsx": (_real_xlsx_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        "txt.txt": (b"plain evidence content", "text/plain"),
        "csv.csv": (b"col1,col2\n1,2", "text/csv"),
    }


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="evidence-test-"))
class EvidenceViewTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(shutil.rmtree, self._media_root(), ignore_errors=True)
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.other_supervisor = make_user("planner2", "supervisor", division="it_payment_systems")
        self.auditor = make_user("auditor1", "auditor")
        self.auditor2 = make_user("auditor2", "auditor")
        self.auditor3 = make_user("auditor3", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.sysadmin = make_user("sysadmin1", "sysadmin")
        self.auditee = make_user("auditee1", "auditee")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            planned_hours=120,
            created_by=self.head,
            updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة تدقيق حوكمة تقنية المعلومات",
            linked_entity=self.entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor2)
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        self.procedure = WorkProgramProcedure.objects.create(
            work_program=program,
            sequence=1,
            description="مراجعة مصفوفة الصلاحيات",
        )
        self._create_workpaper()
        self.workpaper = Workpaper.objects.get(title_ar="اختبار عناصر التحكم في الوصول")

    @staticmethod
    def _media_root():
        from django.conf import settings

        return settings.MEDIA_ROOT

    def _create_workpaper(self):
        _login(self.client, "auditor1")
        self.client.post(
            reverse("workpapers:workpaper_create", args=[self.procedure.pk]),
            {
                "title_ar": "اختبار عناصر التحكم في الوصول",
                "title_en": "Access control testing",
                "description": "أوراق إثبات مراجعة الصلاحيات",
            },
        )

    def _upload_url(self):
        return reverse("workpapers:evidence_upload", args=[self.workpaper.pk])

    def _download_url(self, evidence):
        return reverse("workpapers:evidence_download", args=[self.workpaper.pk, evidence.pk])

    def _withdraw_url(self, evidence):
        return reverse("workpapers:evidence_withdraw", args=[self.workpaper.pk, evidence.pk])

    def _upload(self, name="txt.txt", filename=None, attest=True, content=None, **login_as):
        if content is None:
            content, content_type = _sample_files()[name]
        else:
            content_type = _sample_files()[name][1]
        _login(self.client, login_as.get("user", "auditor1"))
        data = {}
        if attest:
            data["pan_attestation"] = "on"
        return self.client.post(
            self._upload_url(),
            {"file": SimpleUploadedFile(filename or name, content, content_type), **data},
            format="multipart",
        )

    def test_preparer_uploads_each_allowed_type(self):
        for index, (name, (content, content_type)) in enumerate(_sample_files().items(), start=1):
            response = self._upload(name, filename=f"دليل {index} {name}")
            self.assertEqual(response.status_code, 302)
        self.assertEqual(self.workpaper.evidence_files.filter(is_deleted=False).count(), len(_sample_files()))
        evidence = self.workpaper.evidence_files.first()
        self.assertEqual(evidence.uploaded_by, self.auditor)
        self.assertTrue(evidence.pan_attestation)
        self.assertInAuditLog("evidence_uploaded", username="auditor1")

    def test_upload_records_sha256_size_and_original_name(self):
        content, content_type = _sample_files()["pdf.pdf"]
        self._upload("pdf.pdf", content=content)
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        self.assertEqual(evidence.original_filename, "pdf.pdf")
        self.assertEqual(evidence.size_bytes, len(content))
        self.assertEqual(evidence.sha256, hashlib.sha256(content).hexdigest())
        self.assertEqual(evidence.content_type, content_type)
        self.assertTrue(evidence.file.storage.exists(evidence.file.name))

    def test_upload_requires_pan_attestation(self):
        response = self._upload(attest=False)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EvidenceFile.objects.exists())

    def test_upload_rejects_disallowed_extension(self):
        response = self._upload("txt.txt", filename="payload.exe")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EvidenceFile.objects.exists())
        self.assertInAuditLog("evidence_uploaded", username="auditor1", result="failed")

    def test_upload_rejects_signature_mismatch(self):
        _login(self.client, "auditor1")
        response = self.client.post(
            self._upload_url(),
            {
                "file": SimpleUploadedFile("fake.png", b"not-a-png", "image/png"),
                "pan_attestation": "on",
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EvidenceFile.objects.exists())

    def test_upload_rejects_pan_in_text_file(self):
        _login(self.client, "auditor1")
        response = self.client.post(
            self._upload_url(),
            {
                "file": SimpleUploadedFile("leak.txt", b"card: 4111111111111111", "text/plain"),
                "pan_attestation": "on",
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EvidenceFile.objects.exists())

    def test_upload_rejects_pan_in_filename(self):
        response = self._upload("txt.txt", filename="report 4111111111111111.txt")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EvidenceFile.objects.exists())

    def test_upload_rejects_oversized_file(self):
        oversized = SimpleUploadedFile(
            "big.pdf",
            b"%PDF-" + b"0" * (MAX_FILE_SIZE_BYTES + 1 - 5),
            "application/pdf",
        )
        _login(self.client, "auditor1")
        response = self.client.post(self._upload_url(), {"file": oversized, "pan_attestation": "on"}, format="multipart")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EvidenceFile.objects.exists())

    def test_upload_requires_preparer(self):
        response = self._upload(user="auditor2")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EvidenceFile.objects.exists())

    def test_upload_requires_team_membership(self):
        response = self._upload(user="auditor3")
        self.assertEqual(response.status_code, 404)
        self.assertFalse(EvidenceFile.objects.exists())

    def test_upload_denied_for_viewer_sysadmin_auditee(self):
        for username in ("watcher", "sysadmin1", "auditee1"):
            response = self._upload(user=username)
            self.assertIn(response.status_code, {403, 404})
        self.assertFalse(EvidenceFile.objects.exists())

    def test_upload_refused_for_terminal_engagement(self):
        Engagement.objects.filter(pk=self.engagement.pk).update(status="cancelled")
        response = self._upload()
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EvidenceFile.objects.exists())

    def test_download_serves_original_file_to_visible_roles(self):
        content, _ = _sample_files()["txt.txt"]
        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        for username in ("auditor1", "auditor2", "planner", "chief"):
            _login(self.client, username)
            response = self.client.get(self._download_url(evidence))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(b"".join(response.streaming_content), content)
            disposition = response["Content-Disposition"]
            self.assertIn("attachment", disposition)

    def test_download_is_recorded_in_the_audit_log_with_its_context(self):
        """تنزيل الدليل حدث تدقيق (كتنزيل مرفقات الردود): من نزّل وأي دليل ومن أي مهمة وببصمته."""
        from apps.auditlog.models import AuditEvent

        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        _login(self.client, "planner")
        self.assertEqual(self.client.get(self._download_url(evidence)).status_code, 200)
        event = self.assertInAuditLog("evidence_downloaded", username="planner")
        self.assertEqual(event.object_type, "EvidenceFile")
        self.assertEqual(event.object_id, str(evidence.id))
        self.assertEqual(event.detail["engagement_number"], self.engagement.engagement_number)
        self.assertEqual(event.detail["workpaper_id"], str(self.workpaper.id))
        self.assertEqual(event.detail["original_filename"], evidence.original_filename)
        self.assertEqual(event.detail["sha256"], evidence.sha256)
        self.assertEqual(AuditEvent.objects.filter(event_code="evidence_downloaded").count(), 1)

    def test_every_download_is_its_own_event_and_names_the_downloader(self):
        from apps.auditlog.models import AuditEvent

        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        for username in ("auditor1", "auditor2", "planner", "chief", "planner"):
            _login(self.client, username)
            self.client.get(self._download_url(evidence))
        names = list(AuditEvent.objects.filter(event_code="evidence_downloaded").order_by("created_at").values_list("username_snapshot", flat=True))
        self.assertEqual(names, ["auditor1", "auditor2", "planner", "chief", "planner"])

    def test_refused_unknown_or_withdrawn_downloads_are_not_recorded(self):
        """لا ملف أُعيد فلا حدث تنزيل (نمط `attachment_download` القائم: الرفض يسبق التسجيل)."""
        from apps.auditlog.models import AuditEvent

        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        for username in ("watcher", "sysadmin1", "auditee1", "auditor3"):
            _login(self.client, username)
            self.client.get(self._download_url(evidence))
        _login(self.client, "auditor1")
        self.client.get(reverse("workpapers:evidence_download", args=[self.workpaper.pk, "00000000-0000-0000-0000-000000000000"]))
        self.client.post(self._withdraw_url(evidence))
        self.client.get(self._download_url(evidence))
        self.assertFalse(AuditEvent.objects.filter(event_code="evidence_downloaded").exists())

    def test_download_fails_closed_when_the_audit_record_fails(self):
        """فشل التسجيل يفشل الإجراء (AGENTS §5): لا ملف يخرج دون أثر."""
        from unittest import mock

        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        _login(self.client, "planner")
        with mock.patch("apps.workpapers.views.record", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                self.client.get(self._download_url(evidence))

    def test_download_event_has_a_human_label_in_the_audit_log(self):
        from apps.auditlog.labels import event_label

        self.assertNotEqual(str(event_label("evidence_downloaded")), "evidence_downloaded")

    def test_download_denied_for_outsiders(self):
        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        for username in ("watcher", "sysadmin1", "auditee1", "auditor3"):
            _login(self.client, username)
            response = self.client.get(self._download_url(evidence))
            self.assertIn(response.status_code, {403, 404})

    def test_download_rejects_unknown_evidence(self):
        self._upload("txt.txt")
        _login(self.client, "auditor1")
        response = self.client.get(
            reverse("workpapers:evidence_download", args=[self.workpaper.pk, "00000000-0000-0000-0000-000000000000"])
        )
        self.assertEqual(response.status_code, 404)

    def test_uploader_withdraws_before_review(self):
        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        response = self.client.post(self._withdraw_url(evidence))
        self.assertEqual(response.status_code, 302)
        evidence.refresh_from_db()
        self.assertTrue(evidence.is_deleted)
        self.assertEqual(evidence.deleted_by, self.auditor)
        self.assertIsNotNone(evidence.deleted_at)
        self.assertInAuditLog("evidence_withdrawn", username="auditor1")

    def test_withdraw_requires_uploader(self):
        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        _login(self.client, "auditor2")
        response = self.client.post(self._withdraw_url(evidence))
        self.assertEqual(response.status_code, 302)
        evidence.refresh_from_db()
        self.assertFalse(evidence.is_deleted)

    def test_withdraw_refused_after_review(self):
        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        self.client.post(reverse("workpapers:workpaper_submit", args=[self.workpaper.pk]))
        _login(self.client, "planner")
        self.client.post(
            reverse("workpapers:workpaper_review", args=[self.workpaper.pk]),
            {"review_notes": "مراجعة"},
        )
        _login(self.client, "auditor1")
        response = self.client.post(self._withdraw_url(evidence))
        self.assertEqual(response.status_code, 302)
        evidence.refresh_from_db()
        self.assertFalse(evidence.is_deleted)

    def test_withdrawn_evidence_hidden_from_list_and_download(self):
        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        self.client.post(self._withdraw_url(evidence))
        _login(self.client, "auditor1")
        response = self.client.get(reverse("workpapers:workpaper_detail", args=[self.workpaper.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, evidence.original_filename)
        download = self.client.get(self._download_url(evidence))
        self.assertEqual(download.status_code, 404)

    def test_full_lifecycle_upload_download_withdraw(self):
        content, _ = _sample_files()["pdf.pdf"]
        self._upload("pdf.pdf")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        _login(self.client, "planner")
        self.assertEqual(self.client.get(self._download_url(evidence)).status_code, 200)
        _login(self.client, "auditor1")
        self.client.post(self._withdraw_url(evidence))
        self.assertEqual(EvidenceFile.objects.filter(is_deleted=False).count(), 0)
        self.assertInAuditLog("evidence_uploaded", username="auditor1")
        self.assertInAuditLog("evidence_withdrawn", username="auditor1")
