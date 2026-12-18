"""التصفية الحية J-M (P3-د، tasks/plan-ui-shell-interaction.md §3.4): الحقول النصية في `{% filters %}` تُطبَّق بعد 300ms من آخر كتابة.

لا `eval` (allowEval=false) فلا مرشحات hx-trigger: مؤقّت JS يرسل النموذج نفسه؛ والتواريخ لا تُرسَل إلا فارغة أو مكتملة؛
والتركيب (IME) لا يُرسل أثناءه؛ و`hx-sync=replace` يُلغي الطلب الأقدم فلا تتقدّم نتيجة قديمة على جديدة.
"""
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER, account
from apps.accounts.management.commands.seed_roles import Command as SeedRoles


@FAST_HASHER
class LiveFilterTests(BrowserTestCase):
    def setUp(self):
        SeedRoles().handle()
        self.user = account("live1", "head")
        self.cookie = session_cookie(self.user, self.live_server_url)

    def open(self, path, width=1400):
        page = self.new_context(width=width, height=820, locale="ar", dark=False, cookies=[self.cookie]).new_page()
        self.reqs = []
        page.on("request", lambda r: self.reqs.append(r.url) if r.headers.get("hx-request") and not r.headers.get("hx-boosted") else None)
        page.goto(self.live_server_url + path, wait_until="networkidle")
        return page

    def type_slowly(self, page, selector, text, gap=80):
        page.focus(selector)
        for ch in text:
            page.keyboard.type(ch)
            page.wait_for_timeout(gap)

    # الحقول النصية
    def test_typing_filters_after_a_pause_without_leaving_the_field(self):
        page = self.open("/universe/")
        self.type_slowly(page, "form.uas-filters input[name=q]", "abc")
        page.wait_for_timeout(900)
        self.assertEqual(len(self.reqs), 1, self.reqs)
        self.assertIn("q=abc", self.reqs[0])
        self.assertIn("q=abc", page.url)

    def test_one_request_per_burst_not_per_keystroke(self):
        page = self.open("/universe/")
        self.type_slowly(page, "form.uas-filters input[name=q]", "abcdef", gap=60)
        page.wait_for_timeout(900)
        self.assertEqual(len(self.reqs), 1, f"طلب لكل ضغطة: {self.reqs}")

    def test_two_pauses_make_two_requests(self):
        page = self.open("/universe/")
        self.type_slowly(page, "form.uas-filters input[name=q]", "ab")
        page.wait_for_timeout(700)
        self.type_slowly(page, "form.uas-filters input[name=q]", "c")
        page.wait_for_timeout(700)
        self.assertEqual(len(self.reqs), 2, self.reqs)

    def test_focus_and_caret_survive_the_swap(self):
        page = self.open("/universe/")
        self.type_slowly(page, "form.uas-filters input[name=q]", "xyz")
        page.wait_for_timeout(900)
        self.assertEqual(page.evaluate("document.activeElement.getAttribute('name')"), "q")
        self.assertEqual(page.evaluate("document.activeElement.selectionStart"), 3)

    def test_results_container_is_marked_busy_only_while_the_request_runs(self):
        page = self.open("/universe/")
        self.type_slowly(page, "form.uas-filters input[name=q]", "abc")
        page.wait_for_timeout(900)
        self.assertIsNone(page.get_attribute("#entity-results", "aria-busy"))

    def test_text_field_in_another_list_filters_too(self):
        page = self.open("/audit-log/")
        self.type_slowly(page, "input[name=username]", "head")
        page.wait_for_timeout(900)
        self.assertEqual(len(self.reqs), 1, self.reqs)
        self.assertIn("username=head", self.reqs[0])

    # التواريخ
    def test_partial_date_is_not_sent(self):
        page = self.open("/audit-log/")
        self.type_slowly(page, "input[name=from]", "2026/1")
        page.wait_for_timeout(800)
        self.assertEqual(self.reqs, [], f"تاريخ ناقص أُرسل فأثار خطأ تحقق أثناء الكتابة: {self.reqs}")

    def test_complete_date_is_sent_once(self):
        page = self.open("/audit-log/")
        self.type_slowly(page, "input[name=from]", "2026/12/01", gap=40)
        page.wait_for_timeout(900)
        self.assertEqual(len(self.reqs), 1, self.reqs)
        self.assertIn("from=2026%2F12%2F01", self.reqs[0].replace("/", "%2F") if "from=2026/12/01" in self.reqs[0] else self.reqs[0])

    def test_clearing_a_date_applies_the_empty_filter(self):
        page = self.open("/audit-log/?from=2026/12/01")
        page.fill("input[name=from]", "")
        page.wait_for_timeout(900)
        self.assertEqual(len(self.reqs), 1, self.reqs)

    # التركيب (IME)
    def test_input_during_composition_is_not_sent_until_it_ends(self):
        page = self.open("/universe/")
        page.focus("form.uas-filters input[name=q]")
        page.evaluate("""() => {
            const el = document.querySelector("form.uas-filters input[name=q]");
            el.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));
            el.value = 'ن';
            el.dispatchEvent(new InputEvent('input', {bubbles: true, isComposing: true}));
        }""")
        page.wait_for_timeout(800)
        self.assertEqual(self.reqs, [], "أُرسل أثناء التركيب")
        page.evaluate("document.querySelector('form.uas-filters input[name=q]').dispatchEvent(new CompositionEvent('compositionend', {bubbles: true}))")
        page.wait_for_timeout(800)
        self.assertEqual(len(self.reqs), 1, self.reqs)

    # ما لا يتغيّر
    def test_selects_still_apply_on_change(self):
        page = self.open("/tasks/")
        page.select_option("select[name=status]", index=1)
        page.wait_for_timeout(700)
        self.assertEqual(len(self.reqs), 1, self.reqs)

    def test_apply_button_and_enter_still_work(self):
        page = self.open("/universe/")
        page.fill("form.uas-filters input[name=q]", "")
        page.focus("form.uas-filters input[name=q]")
        page.keyboard.type("q1")
        page.keyboard.press("Enter")
        page.wait_for_timeout(250)  # أسرع من 300ms: Enter فوري
        self.assertGreaterEqual(len(self.reqs), 1)

    def test_filter_forms_abort_the_older_request(self):
        page = self.open("/universe/")
        self.assertEqual(page.get_attribute("form.uas-filters", "hx-sync"), "this:replace")

    # ملاحظات Codex على PR #124
    def test_deleting_a_digit_before_the_timer_fires_cancels_the_pending_send(self):
        page = self.open("/audit-log/")
        page.focus("input[name=from]")
        page.keyboard.type("2026/12/01", delay=25)  # مكتمل فيُجدول المؤقّت
        page.keyboard.press("Backspace")            # ناقص قبل 300ms ← يجب إلغاء الإرسال
        page.wait_for_timeout(900)
        self.assertEqual(self.reqs, [], f"أُرسل تاريخ ناقص بعد حذف رقم: {self.reqs}")

    def test_composition_starting_after_a_scheduled_send_cancels_it(self):
        page = self.open("/universe/")
        page.focus("form.uas-filters input[name=q]")
        page.evaluate("""() => {
            const el = document.querySelector('form.uas-filters input[name=q]');
            el.value = 'ab';
            el.dispatchEvent(new InputEvent('input', {bubbles: true}));      // يُجدوِل
            el.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));  // ثم يبدأ التركيب
        }""")
        page.wait_for_timeout(800)
        self.assertEqual(self.reqs, [], "أُرسل أثناء التركيب بمؤقّت سابق له")

    def test_clearing_a_field_after_a_change_triggered_request_is_not_swallowed(self):
        page = self.open("/universe/")
        sel = "form.uas-filters input[name=q]"
        page.focus(sel)
        page.keyboard.type("abc")
        page.keyboard.press("Tab")          # change قبل 300ms ← طلب change من htmx بالقيمة abc
        page.wait_for_timeout(700)
        self.assertEqual(len(self.reqs), 1, self.reqs)
        page.focus(sel)
        page.keyboard.press("Control+a")
        page.keyboard.press("Delete")
        page.keyboard.press("Tab")          # مسح ثم مغادرة قبل 300ms: يجب ألا يُبتلع
        page.wait_for_timeout(700)
        self.assertEqual(len(self.reqs), 2, f"بقيت النتائج مفلترة بقيمة قديمة: {self.reqs}")
        self.assertNotIn("q=abc", self.reqs[-1])

    def test_calendar_picker_value_reaches_the_named_date_field(self):
        """الحقل الأصلي `.uas-date__native` بلا name فلا تتغير serialize() عند اختياره؛ ابتلاع change فيه كان يمنع نسخ التاريخ إلى حقل from."""
        page = self.open("/audit-log/")
        self.assertEqual(page.locator("input[name=from]").input_value(), "")
        page.evaluate(
            "() => { const n = document.querySelector('input[name=from]').parentNode.querySelector('.uas-date__native');"
            " n.value = '2026-12-05'; n.dispatchEvent(new Event('change', {bubbles: true})); }"
        )
        page.wait_for_timeout(900)
        self.assertEqual(page.locator("input[name=from]").input_value(), "2026/12/05", "التقويم لم ينسخ التاريخ إلى الحقل المسمّى")
        self.assertEqual(len(self.reqs), 1, self.reqs)
        self.assertIn("from=2026", self.reqs[0])
