import hashlib
import io

import pikepdf

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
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
from apps.workpapers.evidence import contains_pan
from apps.workpapers.evidence import luhn_valid
from apps.workpapers.evidence import validate_upload
from apps.workpapers.models import EvidenceFile
from apps.workpapers.models import Status
from apps.workpapers.models import Workpaper
from apps.workpapers.storage import evidence_upload_to

from tests.base import BaseUserTestCase
from tests.base import make_user


class EvidenceScanTests(BaseUserTestCase):
    def test_luhn_validation(self):
        self.assertTrue(luhn_valid("4111111111111111"))
        self.assertFalse(luhn_valid("4111111111111112"))

    def test_contains_pan_detects_valid_numbers_with_separators(self):
        self.assertTrue(contains_pan("رقم البطاقة: 4111 1111 1111 1111 في الكشف"))
        self.assertTrue(contains_pan("PAN=4111111111111111"))
        self.assertFalse(contains_pan("4111111111111112 ليس رقماً صالحاً"))
        self.assertFalse(contains_pan("مسودّة 1234567890123 غير صالحة"))

    def test_pan_in_masked_form_ignored(self):
        self.assertFalse(contains_pan("411111******1111"))


class EvidenceFileTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.auditor2 = make_user("auditor2", "auditor")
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
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        self.procedure = WorkProgramProcedure.objects.create(
            work_program=program,
            sequence=1,
            description="مراجعة مصفوفة الصلاحيات",
        )
        self.workpaper = Workpaper.objects.create(
            procedure=self.procedure,
            title_ar="اختبار عناصر التحكم في الوصول",
            prepared_by=self.auditor,
            created_by=self.auditor,
        )

    def _file(self, content=b"sample evidence content", name="evidence.txt", content_type="text/plain"):
        return SimpleUploadedFile(name, content, content_type=content_type)

    def _upload(self, **extra):
        uploaded = self._file(**extra)
        fields = validate_upload(self.workpaper, uploaded, pan_attestation=True)
        evidence = EvidenceFile(
            workpaper=self.workpaper,
            file=uploaded,
            uploaded_by=self.auditor,
            pan_attestation=True,
            **fields,
        )
        evidence.save()
        return evidence

    def test_valid_upload_records_hash_and_size(self):
        evidence = self._upload()
        self.assertEqual(len(evidence.sha256), 64)
        self.assertEqual(evidence.size_bytes, len(b"sample evidence content"))
        self.assertEqual(evidence.original_filename, "evidence.txt")
        self.assertFalse(evidence.is_deleted)

    def test_sha256_matches_content(self):
        content = b"exactly deterministic content"
        evidence = self._upload(content=content)
        self.assertEqual(evidence.sha256, hashlib.sha256(content).hexdigest())

    def test_attestation_is_mandatory(self):
        uploaded = self._file()
        with self.assertRaises(ValidationError):
            validate_upload(self.workpaper, uploaded, pan_attestation=False)

    def test_size_limit_enforced(self):
        oversized = SimpleUploadedFile("big.pdf", b"%PDF-" + b"0" * (MAX_FILE_SIZE_BYTES + 1 - 5), "application/pdf")
        with self.assertRaises(ValidationError):
            validate_upload(self.workpaper, oversized, pan_attestation=True)

    def test_disallowed_extension_rejected(self):
        uploaded = self._file(name="payload.exe", content=b"MZ")
        with self.assertRaises(ValidationError):
            validate_upload(self.workpaper, uploaded, pan_attestation=True)

    def test_signature_mismatch_rejected(self):
        uploaded = self._file(content=b"not a pdf", name="fake.pdf", content_type="application/pdf")
        with self.assertRaises(ValidationError):
            validate_upload(self.workpaper, uploaded, pan_attestation=True)

    def test_valid_pdf_signature_accepted(self):
        uploaded = self._file(content=b"%PDF-1.7 body", name="report.pdf", content_type="application/pdf")
        fields = validate_upload(self.workpaper, uploaded, pan_attestation=True)
        self.assertEqual(fields["size_bytes"], len(b"%PDF-1.7 body"))

def _pdf_bytes(text):
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(612, 792))
    page.Resources = pikepdf.Dictionary(
        Font=pikepdf.Dictionary(
            F1=pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica)
        )
    )
    page.Contents = pikepdf.Stream(pdf, f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode())
    buffer = io.BytesIO()
    pdf.save(buffer)
    return buffer.getvalue()


    def test_pan_inside_pdf_content_rejected(self):
        uploaded = self._file(
            content=_pdf_bytes("CARD 4111 1111 1111 1111"),
            name="statement.pdf",
            content_type="application/pdf",
        )
        with self.assertRaises(ValidationError):
            validate_upload(self.workpaper, uploaded, pan_attestation=True)

    def test_clean_pdf_content_accepted(self):
        uploaded = self._file(
            content=_pdf_bytes("Invoice total 150000 IQD"),
            name="report.pdf",
            content_type="application/pdf",
        )
        fields = validate_upload(self.workpaper, uploaded, pan_attestation=True)
        self.assertEqual(fields["original_filename"], "report.pdf")

    def test_pan_in_text_file_rejected(self):
        uploaded = self._file(
            content="كشف يحوي 4111111111111111 رقم بطاقة".encode("utf-8"),
            name="statement.csv",
            content_type="text/csv",
        )
        with self.assertRaises(ValidationError):
            validate_upload(self.workpaper, uploaded, pan_attestation=True)

    def test_invalid_luhn_digits_accepted(self):
        uploaded = self._file(
            content="مسودة أرقام 4111111111111112 غير صالحة".encode("utf-8"),
            name="notes.txt",
            content_type="text/plain",
        )
        fields = validate_upload(self.workpaper, uploaded, pan_attestation=True)
        self.assertTrue(fields["sha256"])

    def test_pan_in_original_filename_rejected(self):
        uploaded = self._file(name="4111111111111111.txt")
        with self.assertRaises(ValidationError):
            validate_upload(self.workpaper, uploaded, pan_attestation=True)

    def test_storage_path_unguessable(self):
        uploaded = self._file()
        path = evidence_upload_to(EvidenceFile(workpaper=self.workpaper), uploaded.name)
        self.assertTrue(path.startswith(f"evidence/{self.workpaper.id}/"))
        self.assertNotIn("evidence.txt", path)
        self.assertTrue(path.endswith(".txt"))

    def test_pan_attestation_and_positive_size_are_mandatory(self):
        uploaded = self._file()
        fields = validate_upload(self.workpaper, uploaded, pan_attestation=True)
        with self.assertRaises(ValidationError):
            EvidenceFile(
                workpaper=self.workpaper,
                file=uploaded,
                uploaded_by=self.auditor,
                size_bytes=0,
                original_filename=fields["original_filename"],
                content_type=fields["content_type"],
                sha256=fields["sha256"],
                pan_attestation=True,
            ).save()
        with self.assertRaises(ValidationError):
            EvidenceFile(
                workpaper=self.workpaper,
                file=uploaded,
                uploaded_by=self.auditor,
                size_bytes=fields["size_bytes"],
                original_filename=fields["original_filename"],
                content_type=fields["content_type"],
                sha256=fields["sha256"],
                pan_attestation=False,
            ).save()

    def test_no_hard_delete(self):
        evidence = self._upload()
        with self.assertRaises(ValidationError):
            evidence.delete()

    def test_withdraw_only_by_uploader_before_review(self):
        evidence = self._upload()
        with self.assertRaises(ValidationError):
            evidence.withdraw(self.auditor2)
        evidence.withdraw(self.auditor)
        evidence.refresh_from_db()
        self.assertTrue(evidence.is_deleted)
        self.assertIsNotNone(evidence.deleted_at)

    def test_withdraw_rejected_after_review(self):
        evidence = self._upload()
        self.workpaper.status = Status.SUBMITTED_FOR_REVIEW
        self.workpaper.save()
        self.workpaper.status = Status.REVIEWED
        self.workpaper.reviewed_by = self.supervisor
        self.workpaper.save()
        with self.assertRaises(ValidationError):
            evidence.withdraw(self.auditor)

    def test_withdraw_twice_rejected(self):
        evidence = self._upload()
        evidence.withdraw(self.auditor)
        with self.assertRaises(ValidationError):
            evidence.withdraw(self.auditor)
