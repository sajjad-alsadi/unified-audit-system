"""نافذة تحذير مغادرة نموذج غير محفوظ داخل النظام (tasks/plan-leave-dialog.md §5).

قبل التغيير كان `htmx:confirm` يستدعي `window.confirm` (نافذة المتصفح الأصلية بزرّي OK/Cancel). الآن يُعاد استخدام `#uas-confirm`
بتسميات «البقاء في الصفحة» / «مغادرة دون حفظ»، ويبدأ التركيز على الخيار الآمن، ولا تتسرّب التسميات إلى تأكيدات النماذج.
"""
from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER, account

DIALOG = "#uas-confirm[open]"
STAY = "#uas-confirm [data-confirm-cancel]"
LEAVE = "#uas-confirm [data-confirm-ok]"


@FAST_HASHER
class LeaveDialogTests(BrowserTestCase):
    def setUp(self):
        SeedRoles().handle()
        self.user = account("leavej1", "head")
        self.cookie = session_cookie(self.user, self.live_server_url)

    def open(self, path="/planning/new/", locale="ar", width=1400):
        page = self.new_context(width=width, height=820, locale=locale, dark=False, cookies=[self.cookie]).new_page()
        self.native = []
        page.on("dialog", lambda d: (self.native.append(d.message), d.dismiss()))
        page.goto(self.live_server_url + path, wait_until="networkidle")
        page.evaluate("window.__alive = 'yes'")
        return page

    def dirty_and_click_nav(self, page, href="/universe/"):
        page.fill("#main form input[type=number]", "2031")
        page.click(f".uas-nav a[href='{href}']")
        page.wait_for_selector(DIALOG, timeout=3000)

    def test_leaving_a_dirty_form_uses_the_in_app_dialog_with_safe_focus(self):
        page = self.open()
        self.dirty_and_click_nav(page)
        self.assertEqual(self.native, [], "ظهرت نافذة المتصفح الأصلية")
        self.assertEqual(page.inner_text("#uas-confirm-text").strip(), page.get_attribute("body", "data-leave-msg").strip())
        self.assertEqual(page.inner_text(STAY).strip(), "البقاء في الصفحة")
        self.assertEqual(page.inner_text(LEAVE).strip(), "مغادرة دون حفظ")
        self.assertTrue(page.evaluate("document.activeElement.matches('#uas-confirm [data-confirm-cancel]')"), "التركيز ليس على الخيار الآمن")

    def test_staying_by_button_or_escape_keeps_page_and_data(self):
        for how in ("button", "escape"):
            with self.subTest(how=how):
                page = self.open()
                self.dirty_and_click_nav(page)
                if how == "button":
                    page.click(STAY)
                else:
                    page.keyboard.press("Escape")
                page.wait_for_function("!document.querySelector('#uas-confirm[open]')", timeout=3000)
                self.assertIn("/planning/new/", page.url)
                self.assertEqual(page.input_value("#main form input[type=number]"), "2031")
                self.assertEqual(page.evaluate("window.__alive"), "yes")
                self.assertEqual(self.native, [])

    def test_leaving_proceeds_to_the_destination(self):
        page = self.open()
        self.dirty_and_click_nav(page)
        page.click(LEAVE)
        page.wait_for_url("**/universe/")
        self.assertEqual(page.evaluate("window.__alive"), "yes", "تنقل كامل بدل المعزَّز")
        self.assertEqual(self.native, [])

    def test_clean_form_navigates_without_any_dialog(self):
        page = self.open()
        page.click(".uas-nav a[href='/universe/']")
        page.wait_for_url("**/universe/")
        self.assertEqual(self.native, [])
        self.assertFalse(page.evaluate("!!document.querySelector('#uas-confirm[open]')"))

    def test_leave_labels_do_not_leak_into_form_confirmations(self):
        page = self.open()
        self.dirty_and_click_nav(page)
        page.click(STAY)
        page.wait_for_function("!document.querySelector('#uas-confirm[open]')", timeout=3000)
        self.assertEqual(page.inner_text(STAY).strip(), "إلغاء")
        self.assertEqual(page.inner_text(LEAVE).strip(), "تأكيد")

    def test_english_labels(self):
        page = self.open("/en/planning/new/", locale="en")
        self.dirty_and_click_nav(page, "/en/universe/")
        self.assertEqual(page.inner_text(STAY).strip(), "Stay on page")
        self.assertEqual(page.inner_text(LEAVE).strip(), "Leave without saving")

    def test_dialog_fits_a_phone_without_horizontal_overflow(self):
        page = self.open("/planning/new/", width=360)
        page.evaluate(
            "UAS.askConfirm({message: document.body.getAttribute('data-leave-msg'),"
            " okLabel: document.body.getAttribute('data-leave-go'),"
            " cancelLabel: document.body.getAttribute('data-leave-stay'), onOk: function () {}})"
        )
        page.wait_for_selector(DIALOG, timeout=3000)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 360)
        box = page.locator("#uas-confirm").bounding_box()
        self.assertGreaterEqual(box["x"], 0)
        self.assertLessEqual(box["x"] + box["width"], 360)
