"""رحلة J-F (P2-أ، tasks/plan-ui-auth-forms.md): حقل التاريخ المحلي في المتصفح الحقيقي.

القناع والتقويم تحسين تدريجي فوق حقل نصي صالح بدونهما؛ الخادم هو الضابط (tests/test_ui_dates.py). هنا نثبت التجربة نفسها:
الأرقام الهندية تتحول إلى لاتينية بصيغة yyyy/mm/dd، وزر التقويم يكتب في الحقل بصيغتنا لا بصيغة المتصفح، والإرسال الحقيقي يحفظ.
"""
from django.contrib.auth import get_user_model
from django.test import override_settings

from apps.settings_i18n.models import OfficialHoliday
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.fixtures import build_demo_dataset

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])


@FAST_HASHER
class DateFieldJourneyTests(BrowserTestCase):
    def setUp(self):
        build_demo_dataset()
        cookie = session_cookie(get_user_model().objects.get(username="sys1"), self.live_server_url)
        self.ctx = self.new_context(width=1280, height=900, locale="ar", dark=False, cookies=[cookie])
        self.page = self.ctx.new_page()
        self.page.goto(f"{self.live_server_url}/settings/", wait_until="networkidle")
        self.page.click('[data-inline-editor="add-holiday"]', timeout=4000)
        self.page.wait_for_selector("#uas-editor[open] #add-holiday", timeout=4000)
        self.field = self.page.locator("#add-holiday input[data-date]")

    def test_the_field_is_a_latin_ltr_text_field_with_a_calendar_button(self):
        self.assertEqual(self.field.get_attribute("type"), "text")
        self.assertEqual(self.field.get_attribute("placeholder"), "yyyy/mm/dd")
        button = self.page.locator("#add-holiday .uas-date__btn")
        self.assertEqual(button.count(), 1)
        self.assertTrue(button.get_attribute("aria-label"))
        self.assertEqual(self.page.locator("#add-holiday input.uas-date__native").get_attribute("aria-hidden"), "true")

    def test_arabic_indic_digits_become_latin_with_slashes_while_typing(self):
        self.field.click()
        self.field.press_sequentially("٢٠٢٦١٢١٨")
        self.assertEqual(self.field.input_value(), "2026/12/18")

    def test_hyphens_letters_and_extra_digits_are_normalized(self):
        self.field.click()
        self.field.press_sequentially("2026-12-18abc99")
        self.assertEqual(self.field.input_value(), "2026/12/18")

    def test_backspace_can_remove_the_slash_boundary(self):
        self.field.click()
        self.field.press_sequentially("20261")
        self.assertEqual(self.field.input_value(), "2026/1")
        self.field.press("Backspace")  # البنية محفوظة: يسقط الرقم وتبقى الفاصلة التي كتبها المستخدم أو أُضيفت
        self.assertEqual(self.field.input_value(), "2026/")
        self.field.press("Backspace")
        self.assertEqual(self.field.input_value(), "2026")
        self.field.press("Backspace")
        self.assertEqual(self.field.input_value(), "202")

    def test_calendar_pick_writes_the_display_format_not_the_browser_format(self):
        self.page.evaluate("""() => { const p = document.querySelector('#add-holiday input.uas-date__native'); p.value = '2026-03-04'; p.dispatchEvent(new Event('change', {bubbles: true})); }""")
        self.assertEqual(self.field.input_value(), "2026/03/04")

    def test_submitting_arabic_digits_saves_the_holiday(self):
        self.page.keyboard.press("Escape")
        self.page.fill("#org [name=company_name]", "تعديل غير محفوظ")
        self.page.click('[data-inline-editor="add-holiday"]')
        self.field.click()
        self.field.press_sequentially("٢٠٢٦١٢١٨")
        self.page.fill("#add-holiday #id_name_ar", "عطلة تجريبية")
        self.page.click("#add-holiday button[type=submit]")
        self.page.wait_for_selector("#uas-editor[open]", state="hidden", timeout=5000)
        self.page.wait_for_load_state("networkidle")
        holiday = OfficialHoliday.objects.get(name_ar="عطلة تجريبية")
        self.assertEqual(holiday.date.isoformat(), "2026-12-18")
        self.assertIn("2026/12/18", self.page.locator("#holidays").inner_text())
        self.assertEqual(self.page.input_value("#org [name=company_name]"), "تعديل غير محفوظ")

    def test_no_external_requests_are_made_by_the_component(self):
        external = []
        self.page.on("request", lambda r: external.append(r.url) if not r.url.startswith(self.live_server_url) and not r.url.startswith("data:") else None)
        self.page.goto(f"{self.live_server_url}/settings/", wait_until="networkidle")
        self.assertEqual(external, [])

    # ملاحظة مراجعة Codex على `b04dfd6`: التحرير في منتصف تاريخ موجود لا يعيد توزيع الأرقام عبر الأجزاء ولا يقفز بالمؤشر
    def set_value(self, value):
        self.page.evaluate("v => { const f = document.querySelector('#add-holiday input[data-date]'); f.value = v; }", value)

    def test_replacing_the_month_keeps_the_other_parts(self):
        self.set_value("2026/12/18")
        self.field.focus()
        self.page.evaluate("document.querySelector('#add-holiday input[data-date]').setSelectionRange(5, 7)")
        self.field.press_sequentially("03")
        self.assertEqual(self.field.input_value(), "2026/03/18")

    def test_deleting_the_month_then_typing_it_again_keeps_the_day_in_place(self):
        self.set_value("2026/12/18")
        self.field.focus()
        self.page.evaluate("document.querySelector('#add-holiday input[data-date]').setSelectionRange(5, 7)")
        self.field.press("Backspace")
        self.assertEqual(self.field.input_value(), "2026//18")
        self.field.press_sequentially("07")
        self.assertEqual(self.field.input_value(), "2026/07/18")

    def test_replacing_the_year_keeps_month_and_day(self):
        self.set_value("2026/12/18")
        self.field.focus()
        self.page.evaluate("document.querySelector('#add-holiday input[data-date]').setSelectionRange(0, 4)")
        self.field.press_sequentially("2027")
        self.assertEqual(self.field.input_value(), "2027/12/18")

    def test_an_invalid_character_in_the_middle_is_dropped_without_moving_the_caret_to_the_end(self):
        self.set_value("2026/12/18")
        self.field.focus()
        self.page.evaluate("document.querySelector('#add-holiday input[data-date]').setSelectionRange(3, 3)")
        self.field.press_sequentially("x")
        self.assertEqual(self.field.input_value(), "2026/12/18")
        self.assertEqual(self.page.evaluate("document.querySelector('#add-holiday input[data-date]').selectionStart"), 3)
