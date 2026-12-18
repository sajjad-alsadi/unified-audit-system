"""لوحة الأوامر والاختصارات J-L (P3-ج، tasks/plan-ui-shell-interaction.md §3.3).

Ctrl/⌘+K لوحة تنقل بالأسهم؛ `/` للبحث؛ `?` للاختصارات؛ لا اختصار أثناء الكتابة؛ والتنقل منها معزَّز.
"""
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER, account
from apps.accounts.management.commands.seed_roles import Command as SeedRoles


@FAST_HASHER
class PaletteTests(BrowserTestCase):
    def setUp(self):
        SeedRoles().handle()
        self.user = account("palette1", "head")
        self.cookie = session_cookie(self.user, self.live_server_url)

    def open(self, path="/tasks/", width=1400, locale="ar"):
        page = self.new_context(width=width, height=820, locale=locale, dark=False, cookies=[self.cookie]).new_page()
        page.goto(self.live_server_url + path, wait_until="networkidle")
        page.evaluate("window.__alive = 'yes'")
        return page

    def visible_options(self, page):
        return page.eval_on_selector_all("#uas-palette-list li:not([hidden]) [role=option]", "els => els.map(e => e.getAttribute('href'))")

    def test_ctrl_k_opens_the_palette_with_focus_in_the_input(self):
        page = self.open()
        page.keyboard.press("Control+k")
        self.assertTrue(page.locator("#uas-palette").is_visible())
        self.assertEqual(page.evaluate("document.activeElement.id"), "uas-palette-input")

    def test_meta_k_opens_it_too_and_escape_closes_and_restores_focus(self):
        page = self.open()
        page.focus("#theme-toggle")
        page.keyboard.press("Meta+k")
        self.assertTrue(page.locator("#uas-palette").is_visible())
        page.keyboard.press("Escape")
        self.assertFalse(page.locator("#uas-palette").is_visible())
        self.assertEqual(page.evaluate("document.activeElement.id"), "theme-toggle")

    def test_typing_filters_the_pages(self):
        page = self.open()
        page.keyboard.press("Control+k")
        page.keyboard.type("الخطة")
        options = self.visible_options(page)
        self.assertIn("/planning/", options)
        self.assertNotIn("/universe/", options)

    def test_typing_adds_a_search_entry_pointing_at_the_global_search(self):
        page = self.open()
        page.keyboard.press("Control+k")
        page.keyboard.type("فاتورة 12")
        href = page.get_attribute("#uas-pal-search", "href")
        self.assertTrue(href.startswith("/search/?q="), href)
        self.assertIn("12", href)

    def test_activating_the_search_entry_delivers_the_phrase_to_the_search_page(self):
        """ملاحظة Codex على PR #123: htmx يلتقط href الرابط عند التهيئة، فتعديل الخاصية لا يغيّر مسار الطلب الفعلي ← تضيع العبارة."""
        for activate in ("Enter", "click"):
            with self.subTest(activate=activate):
                page = self.open("/tasks/")
                page.keyboard.press("Control+k")
                page.keyboard.type("فاتورة 12")
                page.keyboard.press("End")  # العنصر الأخير = خانة البحث
                if activate == "Enter":
                    page.keyboard.press("Enter")
                else:
                    page.click("#uas-pal-search")
                page.wait_for_url("**/search/**")
                page.wait_for_selector(".uas-search__summary", timeout=5000)
                self.assertIn("فاتورة 12", page.inner_text("#main .uas-search__summary"), "العبارة لم تصل إلى صفحة البحث")
                self.assertEqual(page.evaluate("window.__alive"), "yes", "التنقل لم يكن معزَّزاً")

    def test_no_matches_shows_the_empty_message_but_keeps_search(self):
        page = self.open()
        page.keyboard.press("Control+k")
        page.keyboard.type("zzzzqqqq")
        self.assertEqual([h for h in self.visible_options(page) if not h.startswith("/search/")], [])
        self.assertTrue(page.locator("#uas-palette .uas-palette__empty").is_visible())

    def test_arrows_and_enter_navigate_with_a_boosted_swap(self):
        page = self.open("/tasks/")
        page.keyboard.press("Control+k")
        page.keyboard.type("عالم")
        self.assertEqual(page.get_attribute("#uas-palette-input", "aria-activedescendant"), "uas-pal-universe")
        page.keyboard.press("Enter")
        page.wait_for_url("**/universe/")
        self.assertEqual(page.evaluate("window.__alive"), "yes", "التنقل من اللوحة أعاد تحميل الصفحة")
        self.assertFalse(page.locator("#uas-palette").is_visible())

    def test_arrow_down_moves_the_active_option(self):
        page = self.open()
        page.keyboard.press("Control+k")
        first = page.get_attribute("#uas-palette-input", "aria-activedescendant")
        page.keyboard.press("ArrowDown")
        second = page.get_attribute("#uas-palette-input", "aria-activedescendant")
        self.assertNotEqual(first, second)
        self.assertEqual(page.get_attribute(f"#{second}", "aria-selected"), "true")
        self.assertEqual(page.get_attribute(f"#{first}", "aria-selected"), "false")

    def test_slash_focuses_the_global_search(self):
        page = self.open()
        page.click("#main", position={"x": 5, "y": 5})
        page.keyboard.press("/")
        self.assertEqual(page.evaluate("document.activeElement.getAttribute('name')"), "q")

    def test_question_mark_opens_the_shortcuts_help(self):
        page = self.open()
        page.click("#main", position={"x": 5, "y": 5})
        page.keyboard.press("?")
        self.assertTrue(page.locator("#uas-shortcuts").is_visible())
        page.keyboard.press("Escape")
        self.assertFalse(page.locator("#uas-shortcuts").is_visible())

    def test_shortcuts_do_not_fire_while_typing_in_a_field(self):
        page = self.open("/planning/new/")
        page.focus("#main form input[type=number]")
        page.keyboard.type("?")
        page.keyboard.type("/")
        self.assertFalse(page.locator("#uas-shortcuts").is_visible())
        self.assertEqual(page.evaluate("document.activeElement.tagName"), "INPUT")
        self.assertNotEqual(page.evaluate("document.activeElement.getAttribute('name')"), "q")

    def test_ctrl_k_does_not_hijack_a_field_being_edited(self):
        """ملاحظة Codex على PR #123: الخطة §3.3 وSTRIDE: لا اختصار والتركيز داخل حقل (يشمل Ctrl/⌘+K)."""
        page = self.open("/planning/new/")
        page.focus("#main form input[type=number]")
        for chord in ("Control+k", "Meta+k"):
            page.keyboard.press(chord)
            self.assertFalse(page.locator("#uas-palette").is_visible(), f"{chord} فتح اللوحة أثناء تحرير حقل")
            self.assertEqual(page.evaluate("document.activeElement.tagName"), "INPUT")
            self.assertNotEqual(page.evaluate("document.activeElement.id"), "uas-palette-input")

    def test_default_of_ctrl_k_is_kept_inside_a_field(self):
        page = self.open("/planning/new/")
        page.focus("#main form input[type=number]")
        prevented = page.evaluate("""() => {
            const e = new KeyboardEvent('keydown', {key: 'k', ctrlKey: true, bubbles: true, cancelable: true});
            document.activeElement.dispatchEvent(e);
            return e.defaultPrevented;
        }""")
        self.assertFalse(prevented, "اعتُرض Ctrl+K داخل حقل فحُجبت وظيفته الأصلية")

    def test_ctrl_k_still_closes_the_open_palette_from_its_own_input(self):
        page = self.open()
        page.keyboard.press("Control+k")
        self.assertTrue(page.locator("#uas-palette").is_visible())
        page.keyboard.press("Control+k")
        self.assertFalse(page.locator("#uas-palette").is_visible())

    def test_topbar_button_opens_the_palette(self):
        page = self.open()
        page.click("#palette-open")
        self.assertTrue(page.locator("#uas-palette").is_visible())

    def test_auditee_palette_lists_only_their_pages(self):
        auditee = account("palette2", "auditee")
        ctx = self.new_context(width=1400, height=820, locale="ar", dark=False, cookies=[session_cookie(auditee, self.live_server_url)])
        page = ctx.new_page()
        page.goto(self.live_server_url + "/responses/my/", wait_until="networkidle")
        page.keyboard.press("Control+k")
        options = self.visible_options(page)
        self.assertEqual(sorted(options), ["/", "/profile/", "/responses/my/"])

    def test_palette_fits_and_is_touchable_on_a_phone(self):
        page = self.open(width=390)
        page.click("#palette-open")
        box = page.locator("#uas-palette").bounding_box()
        self.assertLessEqual(box["x"] + box["width"], 391)
        for i in range(page.locator("#uas-palette-list li:not([hidden]) [role=option]").count()):
            self.assertGreaterEqual(page.locator("#uas-palette-list li:not([hidden]) [role=option]").nth(i).bounding_box()["height"], 44)

    def test_english_page_uses_english_labels(self):
        page = self.open("/en/tasks/", locale="en")
        page.keyboard.press("Control+k")
        page.keyboard.type("audit")
        self.assertIn("/en/universe/", self.visible_options(page))
