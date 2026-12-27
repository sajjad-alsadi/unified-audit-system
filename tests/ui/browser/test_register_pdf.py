"""كشف السجل من نافذته: خطأ الفترة داخلها، ثم تنزيل الملف وإغلاقها."""
from unittest import skipUnless

from django.urls import reverse
from pypdf import PdfReader

from apps.auditlog.models import AuditEvent
from apps.reports.pdf import weasyprint_available
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset

FILE = "register-2020-01-01-2020-12-31.pdf"


@FAST_HASHER
@skipUnless(weasyprint_available(), "WeasyPrint (pango) unavailable")
class RegisterPdfJourneyTests(BrowserTestCase):
    def setUp(self):
        self.demo = build_demo_dataset()
        cookie = session_cookie(self.demo.users["head1"], self.live_server_url)
        self.page = self.new_page(width=1320, height=810, cookies=[cookie])
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))

    def fill(self, first, last):
        for name, value in (("date_from", first), ("date_to", last)):
            self.page.locator(f'#uas-editor [name="{name}"]').fill(value)

    def test_error_in_the_dialog_then_download(self):
        page = self.page
        page.goto(self.live_server_url + reverse("correspondence:entry_list"), wait_until="networkidle")
        listing = page.url
        trigger = page.locator(f'a[href="{reverse("correspondence:register_form")}"]')
        trigger.click()
        editor = page.locator("#uas-editor[open]")
        editor.wait_for()
        self.fill("2020/12/31", "2020/01/01")
        editor.locator('[type="submit"]').click()
        page.locator("#register_date_to_error").wait_for()
        self.assertEqual(AuditEvent.objects.filter(event_code="register_exported").count(), 0)

        self.fill("2020/01/01", "2020/12/31")
        with page.expect_download(timeout=30000) as download:
            editor.locator('[type="submit"]').click()
        self.assertEqual(download.value.suggested_filename, FILE)
        self.assertEqual(len(PdfReader(download.value.path()).pages), 1)
        editor.wait_for(state="hidden")
        self.assertEqual(page.url, listing)
        self.assertTrue(trigger.evaluate("link => link === document.activeElement"))
        self.assertEqual(AuditEvent.objects.filter(event_code="register_exported").count(), 1)
        self.assertEqual(self.errors, [])

    def test_file_without_a_plain_name_is_still_downloaded(self):
        """ترويسة باسم `filename*=` وحده: يُنزَّل الملف باسم افتراضي ولا تظهر رسالة فشل."""
        page = self.page

        def answer(route):
            if route.request.method != "POST":
                return route.continue_()
            route.fulfill(status=200, body=b"%PDF-1.7", headers={
                "Content-Type": "application/pdf", "Content-Disposition": "inline; filename*=utf-8''%D9%83%D8%B4%D9%81.pdf",
            })

        page.goto(self.live_server_url + reverse("correspondence:entry_list"), wait_until="networkidle")
        page.route("**/correspondence/register/**", answer)
        page.locator(f'a[href="{reverse("correspondence:register_form")}"]').click()
        with page.expect_download(timeout=8000) as download:
            page.locator('#uas-editor [type="submit"]').click()
        self.assertEqual(download.value.suggested_filename, "document.pdf")
        page.locator("#uas-editor").wait_for(state="hidden")

    def test_page_without_the_dialog_opens_the_file(self):
        """الرابط المباشر وغياب JavaScript: الصفحة ترسل إلى مسار التوليد نفسه."""
        page = self.page
        page.goto(self.live_server_url + reverse("correspondence:register_form"), wait_until="networkidle")
        with page.expect_response(lambda response: response.request.method == "POST") as answer:
            page.locator('#main form [type="submit"]').first.click()
        self.assertEqual((answer.value.status, answer.value.headers["content-type"]), (200, "application/pdf"))
