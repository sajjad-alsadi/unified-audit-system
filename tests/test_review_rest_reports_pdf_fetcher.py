"""ن-14: محرّك PDF لا يجلب إلا ملفات مجلد الخطوط (لا ملفات محلية أخرى ولا شبكة)."""
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase

from apps.reports import pdf as pdf_service


@skipUnless(pdf_service.weasyprint_available(), "WeasyPrint (pango) unavailable")
class PdfUrlFetcherTests(SimpleTestCase):
    def setUp(self):
        self.fetcher = pdf_service.pdf_url_fetcher()

    def test_font_files_are_allowed(self):
        font = (settings.PDF_FONTS_DIR / "NotoNaskhArabic-Regular.ttf").as_uri()
        response = self.fetcher(font)
        response.close()

    def test_other_local_files_are_refused(self):
        for url in (
            "file:///etc/passwd",
            (settings.BASE_DIR / "config" / "settings.py").as_uri(),
            settings.PDF_FONTS_DIR.as_uri() + "/../../config/settings.py",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.fetcher(url)

    def test_network_urls_are_refused(self):
        for url in ("http://127.0.0.1/", "https://example.invalid/x.png", "ftp://example.invalid/a"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.fetcher(url)

    def test_report_and_pack_renderers_use_the_restricted_fetcher(self):
        import weasyprint

        captured = []
        real_html = weasyprint.HTML

        def spy(*args, **kwargs):
            captured.append(kwargs.get("url_fetcher"))
            return real_html(*args, **kwargs)

        with patch("weasyprint.HTML", side_effect=spy):
            pdf_service.html_to_pdf('<p>x</p><img src="file:///etc/passwd">')
        self.assertEqual(len(captured), 1)
        self.assertIsInstance(captured[0], type(self.fetcher))
