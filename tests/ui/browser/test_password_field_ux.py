"""مؤشر القوة وزر الإظهار ومؤشر التطابق في «تغيير كلمة المرور» (tasks/plan-password-field-ux.md §5).

القياس بالمتصفح (العرض الفعلي) لأن الخلل تخطيطي: المؤشر وسطر القوة والقائمة كانت تمتد بعرض `.field` والحقل أضيق (`--field-w`)،
والمؤشر ظهر خطأً تحت حقل التأكيد، والزر لا يوجد في هذه الصفحة.
"""
from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER, account

NEW = "input[name=new_password1]"
CONFIRM = "input[name=new_password2]"
CURRENT = "input[name=old_password]"
STRONG = "Abcdefgh1234!xyz"  # قيمة تجريبية بلا معنى


@FAST_HASHER
class PasswordFieldUxTests(BrowserTestCase):
    def setUp(self):
        SeedRoles().handle()
        self.user = account("pwux1", "head")
        self.cookie = session_cookie(self.user, self.live_server_url)

    def open(self, path="/password/change/", locale="ar", width=1400):
        page = self.new_context(width=width, height=900, locale=locale, dark=False, cookies=[self.cookie]).new_page()
        page.goto(self.live_server_url + path, wait_until="networkidle")
        return page

    def field_of(self, page, selector):
        return page.locator(f"#main .field:has({selector})")

    def width(self, page, selector):
        return page.evaluate("(s) => document.querySelector(s).getBoundingClientRect().width", selector)

    def test_meter_label_and_checklist_do_not_exceed_the_input_width(self):
        for locale, path in (("ar", "/password/change/"), ("en", "/en/password/change/")):
            with self.subTest(locale=locale):
                page = self.open(path, locale)
                page.fill(NEW, STRONG)
                input_w = page.evaluate(
                    "() => document.querySelector('#main .field:has(input[name=new_password1]) .uas-pw').getBoundingClientRect().width"
                )
                for part in (".uas-pw-meter", ".uas-pw-meter__label", ".uas-pw-checklist"):
                    w = page.evaluate(
                        "(s) => document.querySelector('#main .field:has(input[name=new_password1]) ' + s).getBoundingClientRect().width", part
                    )
                    self.assertLessEqual(w, input_w + 0.5, f"{part} أعرض من صفّ الحقل: {w} > {input_w}")

    def test_the_confirm_field_has_no_strength_meter_or_checklist(self):
        page = self.open()
        page.fill(CONFIRM, STRONG)
        confirm_field = self.field_of(page, CONFIRM)
        self.assertEqual(confirm_field.locator(".uas-pw-meter, .uas-pw-meter__label, .uas-pw-checklist").count(), 0)
        self.assertEqual(self.field_of(page, NEW).locator(".uas-pw-meter").count(), 1)

    def test_toggle_sits_beside_the_input_without_overlap_and_reveals_then_hides(self):
        for locale, path in (("ar", "/password/change/"), ("en", "/en/password/change/")):
            with self.subTest(locale=locale):
                page = self.open(path, locale)
                for selector in (NEW, CONFIRM, CURRENT):
                    field = self.field_of(page, selector)
                    button = field.locator("[data-pw-toggle]")
                    self.assertEqual(button.count(), 1, selector)
                    box_in, box_btn = page.locator(selector).bounding_box(), button.bounding_box()
                    row = field.locator(".uas-pw").bounding_box()
                    overlap_w = min(box_in["x"] + box_in["width"], box_btn["x"] + box_btn["width"]) - max(box_in["x"], box_btn["x"])
                    self.assertLessEqual(overlap_w, 0.5, "الزر يتراكب مع الحقل (يجب أن يجاوره)")
                    self.assertGreaterEqual(min(box_in["x"], box_btn["x"]), row["x"] - 0.5, "خارج صفّ الحقل")
                    self.assertLessEqual(max(box_in["x"] + box_in["width"], box_btn["x"] + box_btn["width"]), row["x"] + row["width"] + 0.5, "خارج صفّ الحقل")
                    self.assertAlmostEqual(box_btn["height"], box_in["height"], delta=1.5, msg="الزر بارتفاع الحقل")
                    page.fill(selector, STRONG)
                    button.click()
                    self.assertEqual(page.get_attribute(selector, "type"), "text")
                    self.assertEqual(button.get_attribute("aria-pressed"), "true")
                    button.click()
                    self.assertEqual(page.get_attribute(selector, "type"), "password")
                    self.assertEqual(button.get_attribute("aria-pressed"), "false")
                    self.assertEqual(page.input_value(selector), STRONG, "القيمة يجب ألا تتغير بالتبديل")

    def test_revealed_password_is_hidden_again_on_pagehide_and_on_submit(self):
        page = self.open()
        page.fill(NEW, STRONG)
        self.field_of(page, NEW).locator("[data-pw-toggle]").click()
        self.assertEqual(page.get_attribute(NEW, "type"), "text")
        page.evaluate("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(page.get_attribute(NEW, "type"), "password")
        self.assertEqual(self.field_of(page, NEW).locator("[data-pw-toggle]").get_attribute("aria-pressed"), "false")
        self.field_of(page, CONFIRM).locator("[data-pw-toggle]").click()
        self.assertEqual(page.get_attribute(CONFIRM, "type"), "text")
        page.evaluate("document.querySelector('#main form').addEventListener('submit', (e) => e.preventDefault())")
        page.evaluate("document.querySelector('#main form').dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}))")
        self.assertEqual(page.get_attribute(CONFIRM, "type"), "password")

    def test_match_indicator_reports_equal_and_different_values(self):
        for locale, path, same, diff in (
            ("ar", "/password/change/", "متطابقة", "غير متطابقة"),
            ("en", "/en/password/change/", "Match", "Do not match"),
        ):
            with self.subTest(locale=locale):
                page = self.open(path, locale)
                indicator = self.field_of(page, CONFIRM).locator(".uas-pw-match")
                self.assertTrue(indicator.is_hidden(), "المؤشر يجب أن يكون مخفياً والحقل فارغ")
                page.fill(NEW, STRONG)
                page.fill(CONFIRM, STRONG + "x")
                self.assertTrue(indicator.is_visible())
                self.assertEqual(indicator.inner_text().strip(), diff)
                self.assertEqual(indicator.get_attribute("aria-live"), "polite")
                page.fill(CONFIRM, STRONG)
                self.assertEqual(indicator.inner_text().strip(), same)
                page.fill(NEW, STRONG + "y")
                self.assertEqual(indicator.inner_text().strip(), diff, "تعديل الحقل الأول يُحدّث التطابق")
                page.fill(CONFIRM, "")
                self.assertTrue(indicator.is_hidden())

    def test_page_fits_a_phone_without_horizontal_overflow(self):
        page = self.open(width=360)
        page.fill(NEW, STRONG)
        page.fill(CONFIRM, STRONG)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 360)

    def test_force_change_auth_page_shows_the_match_text(self):
        """ملاحظة Codex: صفحات المصادقة (قالب base_auth) يجب أن يظهر فيها نص التطابق فعلاً لا عنصر فارغ."""
        user = account("pwux2", "head", must_change=True)
        cookie = session_cookie(user, self.live_server_url)
        for locale, path, same, diff in (
            ("ar", "/password/force-change/", "متطابقة", "غير متطابقة"),
            ("en", "/en/password/force-change/", "Match", "Do not match"),
        ):
            with self.subTest(locale=locale):
                page = self.new_context(width=1400, height=900, locale=locale, dark=False, cookies=[cookie]).new_page()
                page.goto(self.live_server_url + path, wait_until="networkidle")
                indicator = page.locator(".field:has(input[name=new_password2]) .uas-pw-match")
                page.fill(NEW, STRONG)
                page.fill(CONFIRM, STRONG + "x")
                self.assertEqual(indicator.inner_text().strip(), diff)
                page.fill(CONFIRM, STRONG)
                self.assertEqual(indicator.inner_text().strip(), same)
