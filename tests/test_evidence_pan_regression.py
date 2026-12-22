import io
import zipfile

from django.core.exceptions import ValidationError
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.engagements.models import (
    Engagement,
    EngagementMember,
    WorkProgram,
    WorkProgramProcedure,
    next_sequence,
)
from apps.findings.models import (
    Finding,
    Impact,
    Likelihood,
    Recommendation,
    RiskCategory,
    Source,
    RootCauseCategory,
)
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.responses.evidence import validate_response_attachment
from apps.universe.models import AuditableEntity
from apps.workpapers.evidence import OOXML_MAX_PART_BYTES, validate_file_common, validate_upload
from apps.workpapers.models import Workpaper
from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now

PAN = "4111 1111 1111 1111"
PAN_PLAIN = "4111111111111111"


def _validate(uploaded):
    return validate_file_common(
        uploaded,
        max_size_bytes=50 * 1024 * 1024,
        size_error="size",
        extension_error="extension",
        magic_error="magic",
        pan_text_error="pan_text",
        pan_name_error="pan_name",
        text_scan_error="text_scan",
        pdf_scan_error="pdf_scan",
        ooxml_scan_error="ooxml_scan",
    )


def _docx_xml(body):
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{body}</w:t></w:r></w:p></w:body></w:document>"
    ).encode()


def _make_ooxml(name, members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, data in members:
            archive.writestr(path, data)
    content_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if name.endswith(".xlsx")
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return SimpleUploadedFile(name, buffer.getvalue(), content_type=content_type)


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class PanEncodingRegressionTests(BaseUserTestCase):
    def _file(self, raw, name, content_type="text/plain"):
        return SimpleUploadedFile(name, raw, content_type=content_type)

    def test_pan_in_cp1256_csv_rejected(self):
        uploaded = self._file(f"الوصف,{PAN}\n".encode("cp1256"), "statement.csv", "text/csv")
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_pan_in_utf16_bom_txt_rejected(self):
        uploaded = self._file(f"وصف {PAN_PLAIN}\n".encode("utf-16"), "statement.txt")
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_pan_in_bomless_utf16_txt_rejected(self):
        uploaded = self._file(f"وصف {PAN_PLAIN}\n".encode("utf-16-le"), "statement.txt")
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_clean_cp1256_arabic_content_accepted(self):
        uploaded = self._file("ملاحظة رقابية دون أرقام بطاقات\n".encode("cp1256"), "notes.txt")
        fields = _validate(uploaded)
        self.assertEqual(fields["original_filename"], "notes.txt")

    def test_truncated_utf16_text_is_rejected_with_a_message(self):
        """نص تعذّر فك ترميزه لا يُثبت خلوه من PAN: يُرفض برسالة لا بخطأ خادم، في مساري الرفع كليهما."""
        paths = {
            "workpaper": lambda file: validate_upload(None, file, True),
            "response": validate_response_attachment,
        }
        for path, validate in paths.items():
            for name in ("notes.txt", "statement.csv"):
                with self.subTest(path=path, name=name):
                    with self.assertRaises(ValidationError) as caught:
                        validate(self._file(b"\xff\xfeA", name))
                    self.assertIn("تعذر فحص محتوى الملف النصي", str(caught.exception))

    def test_pan_in_filename_rejected(self):
        uploaded = self._file(b"clean content", f"{PAN_PLAIN}.txt")
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_pan_as_xml_numeric_references_in_docx_rejected(self):
        body = "".join(f"&#{ord(ch)};" for ch in PAN_PLAIN)
        uploaded = _make_ooxml("statement.docx", [("word/document.xml", _docx_xml(body))])
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def _docx_xml_encoded(self, body, encoding):
        xml = (
            '<?xml version="1.0" encoding="UTF-16" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{body}</w:t></w:r></w:p></w:body></w:document>"
        )
        return xml.encode(encoding)

    def test_pan_in_utf16_bom_docx_rejected(self):
        uploaded = _make_ooxml("statement.docx", [("word/document.xml", self._docx_xml_encoded(PAN_PLAIN, "utf-16"))])
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_pan_in_bomless_utf16_le_docx_rejected(self):
        uploaded = _make_ooxml("statement.docx", [("word/document.xml", self._docx_xml_encoded(PAN_PLAIN, "utf-16-le"))])
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_pan_in_bomless_utf16_be_docx_rejected(self):
        uploaded = _make_ooxml("statement.docx", [("word/document.xml", self._docx_xml_encoded(PAN_PLAIN, "utf-16-be"))])
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_pan_in_docx_attribute_value_rejected(self):
        xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:body><w:p><w:r><w:t w:desc="{PAN}"/></w:r></w:p></w:body></w:document>'
        ).encode()
        uploaded = _make_ooxml("statement.docx", [("word/document.xml", xml)])
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_pan_split_by_newline_in_docx_rejected(self):
        xml = (
            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            b"<w:body><w:p><w:r><w:t>4111\n1111 1111 1111</w:t></w:r></w:p></w:body></w:document>"
        )
        uploaded = _make_ooxml("statement.docx", [("word/document.xml", xml)])
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_pan_split_by_tab_in_xlsx_rejected(self):
        uploaded = _make_ooxml(
            "ledger.xlsx",
            [
                ("[Content_Types].xml", b"<Types/>"),
                ("xl/sharedStrings.xml", b"<sst><si><t>4111\t1111 1111 1111</t></si></sst>"),
            ],
        )
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_pan_as_numeric_references_in_docx_attribute_rejected(self):
        refs = "".join(f"&#{ord(ch)};" for ch in PAN_PLAIN)
        xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:body><w:p><w:r><w:t w:desc="{refs}"/></w:r></w:p></w:body></w:document>'
        ).encode()
        uploaded = _make_ooxml("statement.docx", [("word/document.xml", xml)])
        with self.assertRaises(ValidationError):
            _validate(uploaded)


class OoxmlPanRegressionTests(BaseUserTestCase):
    def test_pan_in_docx_body_rejected(self):
        uploaded = _make_ooxml(
            "report.docx",
            [
                ("[Content_Types].xml", b"<Types/>"),
                ("word/document.xml", _docx_xml(f"بطاقة {PAN_PLAIN}")),
            ],
        )
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_pan_split_across_docx_runs_rejected(self):
        xml = (
            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            b'<w:body><w:p><w:r><w:t>4111</w:t></w:r><w:r><w:t>1111 1111 1111</w:t></w:r></w:p>'
            b'</w:body></w:document>'
        )
        uploaded = _make_ooxml(
            "report.docx",
            [
                ("[Content_Types].xml", b"<Types/>"),
                ("word/document.xml", xml),
            ],
        )
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_pan_in_xlsx_shared_strings_rejected(self):
        uploaded = _make_ooxml(
            "ledger.xlsx",
            [
                ("[Content_Types].xml", b"<Types/>"),
                ("xl/workbook.xml", b"<workbook/>"),
                ("xl/sharedStrings.xml", f'<sst><si><t>{PAN}</t></si></sst>'.encode()),
            ],
        )
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_clean_docx_accepted(self):
        uploaded = _make_ooxml(
            "report.docx",
            [
                ("[Content_Types].xml", b"<Types/>"),
                ("word/document.xml", _docx_xml("تقرير تدقيق سليم دون أرقام")),
            ],
        )
        fields = _validate(uploaded)
        self.assertEqual(fields["original_filename"], "report.docx")

    def test_corrupt_ooxml_rejected(self):
        uploaded = SimpleUploadedFile("broken.docx", b"PK\x03\x04" + b"\x00" * 64, "application/vnd.ms-word")
        with self.assertRaises(ValidationError):
            _validate(uploaded)

    def test_oversized_xml_part_rejected(self):
        huge = b"<v>" + b"1" * (OOXML_MAX_PART_BYTES + 1) + b"</v>"
        uploaded = _make_ooxml(
            "big.xlsx",
            [
                ("[Content_Types].xml", b"<Types/>"),
                ("xl/worksheets/sheet1.xml", huge),
            ],
        )
        with self.assertRaises(ValidationError):
            _validate(uploaded)


class CrossEntityAccessRegressionTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.entity_a = AuditableEntity.objects.create(name_ar="جهة أ", entity_type="department")
        self.entity_b = AuditableEntity.objects.create(name_ar="جهة ب", entity_type="department")
        self.auditee_a = make_user("auditeeA", "auditee", entity=self.entity_a)
        self.auditee_b = make_user("auditeeB", "auditee", entity=self.entity_b)
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق",
            quarter="q2",
            linked_entity=self.entity_a,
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
            title_ar="مهمة جهة أ",
            linked_entity=self.entity_a,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        procedure = WorkProgramProcedure.objects.create(work_program=program, sequence=1, description="إجراء")
        self.workpaper = Workpaper.objects.create(procedure=procedure, title_ar="ورقة عمل", prepared_by=self.auditor)
        self.finding = Finding.objects.create(
            engagement=self.engagement,
            workpaper=self.workpaper,
            title_ar="ملاحظة جهة أ",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="سبب",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="أثر",
            statement="بيان",
            recommendation_summary="توصية",
            prepared_by=self.auditor,
        )
        self.recommendation = Recommendation.objects.create(finding=self.finding, title_ar="ت", text_ar="ن")
        self.finding.submitted_at = timezone.now()
        self.finding.submitted_by = self.head
        self.finding.status = "approved"
        self.finding.approved_by = self.head
        self.finding.approved_at = self.finding.updated_at
        self.finding.save()

    def test_auditee_of_other_entity_gets_404_on_finding(self):
        _login(self.client, "auditeeB")
        response = self.client.get(reverse("responses:auditee_finding_detail", args=[self.finding.pk]))
        self.assertEqual(response.status_code, 404)

    def test_auditee_of_other_entity_gets_404_on_response_form(self):
        _login(self.client, "auditeeB")
        response = self.client.get(reverse("responses:response_create", args=[self.finding.pk]))
        self.assertEqual(response.status_code, 404)

    def test_own_auditee_gets_404_before_finding_is_sent(self):
        _login(self.client, "auditeeA")
        response = self.client.get(reverse("responses:auditee_finding_detail", args=[self.finding.pk]))
        self.assertEqual(response.status_code, 404)
