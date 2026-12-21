"""ن-40: أرشيف مشفَّر لا يعطي 500، وسقف صفحات PDF، ونوع محتوى التنزيل من الامتداد."""

import io
import zipfile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from apps.workpapers import evidence as evidence_module
from apps.workpapers.evidence import OoxmlScanFailed, PdfScanFailed, content_type_for, extract_ooxml_text, extract_pdf_text


def _encrypted_docx():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", "<w:t>secret</w:t>")
    data = bytearray(buffer.getvalue())
    # علامة التشفير (البت 0) في الترويسة المحلية والدليل المركزي: القراءة دون كلمة مرور ترفع RuntimeError.
    data[6] |= 0x1
    central = data.find(b"PK\x01\x02")
    data[central + 8] |= 0x1
    return SimpleUploadedFile("enc.docx", bytes(data))


def _pdf(pages):
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _index in range(pages):
        writer.add_blank_page(width=72, height=72)
    buffer = io.BytesIO()
    writer.write(buffer)
    return SimpleUploadedFile("doc.pdf", buffer.getvalue())


class EvidenceScanHardeningTests(SimpleTestCase):
    def test_encrypted_archive_raises_scan_failure_not_runtime_error(self):
        with self.assertRaises(OoxmlScanFailed):
            extract_ooxml_text(_encrypted_docx())

    def test_pdf_over_page_limit_rejected(self):
        with patch.object(evidence_module, "PDF_MAX_PAGES", 2):
            with self.assertRaises(PdfScanFailed):
                extract_pdf_text(_pdf(3))
            self.assertEqual(extract_pdf_text(_pdf(2)).strip(), "")

    def test_download_content_type_from_extension(self):
        self.assertEqual(content_type_for("report.PDF"), "application/pdf")
        self.assertEqual(content_type_for("notes.txt"), "text/plain")
        self.assertEqual(content_type_for("noext"), "application/octet-stream")
