"""نموذج الوارد في المتصفح: مجموع الملفات يُفحص قبل الإرسال، في الصفحة وفي النافذة."""
from django.urls import reverse

from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset


@FAST_HASHER
class IncomingUploadSizeTests(BrowserTestCase):
    def test_files_over_the_total_are_cleared_with_a_message(self):
        user = build_demo_dataset().users["head1"]
        page = self.new_page(cookies=[session_cookie(user, self.live_server_url)])
        for in_dialog in (False, True):
            with self.subTest(in_dialog=in_dialog):
                name = "entry_list" if in_dialog else "incoming_create"
                page.goto(self.live_server_url + reverse(f"correspondence:{name}"), wait_until="networkidle")
                if in_dialog:
                    page.locator(f"a[data-editor][href='{reverse('correspondence:incoming_create')}']").first.click()
                    page.wait_for_selector("#uas-editor[open] [name=files]")
                form = page.locator("form[data-max-bytes]")
                form.evaluate("form => form.setAttribute('data-max-bytes', '10')")
                form.locator("[name=subject]").fill("كتاب تجريبي")
                files = [{"name": f"{i}.txt", "mimeType": "text/plain", "buffer": b"123456"} for i in range(2)]
                form.locator("[name=files]").set_input_files(files)
                alert = form.locator("p.alert-error[role=alert]:visible")
                self.assertIn("مجموع الملفات", alert.inner_text())
                self.assertEqual(form.locator("[name=files]").evaluate("input => input.files.length"), 0)
                form.locator("[name=files]").set_input_files(files[:1])
                self.assertEqual(alert.count(), 0)
                self.assertEqual(form.locator("[name=files]").evaluate("input => input.files.length"), 1)
                self.assertEqual(form.locator("[name=subject]").input_value(), "كتاب تجريبي")
