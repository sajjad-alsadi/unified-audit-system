"""رحلات التنقل المعزَّز J-G…J-K (P3-ب، tasks/plan-ui-shell-interaction.md §5).

التعزيز للروابط ونماذج GET فقط؛ النماذج POST والتنزيل والرفع واللغة والخروج تبقى تنقلاً أصلياً.
أي استجابة ليست صدفة كاملة (خطأ، تنزيل، صفحة دخول) تُحوَّل تلقائياً إلى تنقل كامل.
"""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import UserSession
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER, account


@FAST_HASHER
class BoostedNavigationTests(BrowserTestCase):
    def setUp(self):
        SeedRoles().handle()
        self.user = account("boostj1", "head")
        self.cookie = session_cookie(self.user, self.live_server_url)

    def open(self, path="/tasks/", width=1400):
        page = self.new_context(width=width, height=820, locale="ar", dark=False, cookies=[self.cookie]).new_page()
        page.goto(self.live_server_url + path, wait_until="networkidle")
        page.evaluate("window.__alive = 'yes'")
        return page

    def go(self, page, href):
        page.click(f".uas-nav a[href='{href}']")
        page.wait_for_url(f"**{href}")
        page.wait_for_function("document.activeElement && document.activeElement.tagName === 'H1'", timeout=5000)

    # J-G
    def test_nav_link_swaps_main_without_reloading_the_page(self):
        page = self.open("/tasks/")
        before_title = page.title()
        self.go(page, "/universe/")
        self.assertEqual(page.evaluate("window.__alive"), "yes", "الصفحة أُعيد تحميلها بالكامل")
        self.assertNotEqual(page.title(), before_title)
        self.assertEqual(page.evaluate("document.title"), page.title())

    def test_links_that_are_replaced_by_their_own_navigation_do_not_nest_the_app(self):
        # الجرس ومسار التنقل يُستبدلان مع كل انتقال (hx-select-oob)؛ كان النقر عليهما يُدرج الصفحة كاملة داخل #main
        page = self.open("/engagements/")
        for selector, path in (("#uas-notif", "/notifications/"), ("#uas-notif", "/notifications/"), ("#uas-crumbs a", "/")):
            page.click(selector)
            page.wait_for_url(f"**{path}")
            page.wait_for_function("document.activeElement && document.activeElement.tagName === 'H1'", timeout=5000)
            self.assertEqual(page.evaluate("['#shell', '#main', '#uas-notif', 'h1'].map(s => document.querySelectorAll(s).length)"), [1, 1, 1, 1], selector)
        self.assertEqual(page.evaluate("window.__alive"), "yes")

    def test_shell_state_follows_the_new_page(self):
        page = self.open("/tasks/")
        self.go(page, "/universe/")
        current = page.eval_on_selector_all(".uas-nav [aria-current=page]", "els => els.map(e => e.getAttribute('href'))")
        self.assertEqual(current, ["/universe/"])
        self.assertIn("عالم التدقيق", page.inner_text("#uas-crumbs"))

    def test_focus_moves_to_the_heading_and_title_is_announced(self):
        page = self.open("/tasks/")
        self.go(page, "/engagements/")
        self.assertEqual(page.evaluate("document.activeElement.tagName"), "H1")
        page.wait_for_function("document.getElementById('uas-live').textContent.length > 0", timeout=3000)
        self.assertEqual(page.inner_text("#uas-live").strip(), page.title().strip())

    def test_back_button_refetches_from_the_server_not_a_cached_snapshot(self):
        page = self.open("/tasks/")
        self.go(page, "/universe/")
        page.go_back()
        page.wait_for_url("**/tasks/")
        page.wait_for_timeout(1000)  # refreshOnHistoryMiss: إعادة تحميل كاملة من الخادم
        page.wait_for_load_state("networkidle")
        self.assertEqual(page.eval_on_selector("#main h1", "e => e.textContent.trim()"), "مهامي")
        self.assertFalse([k for k in page.evaluate("Object.keys(localStorage)") if k.startswith("htmx")])

    def test_many_navigations_keep_working_and_leave_no_snapshots(self):
        page = self.open("/tasks/")
        for href in ("/universe/", "/planning/", "/engagements/", "/tasks/", "/universe/"):
            self.go(page, href)
        self.assertEqual(page.evaluate("window.__alive"), "yes")
        self.assertEqual(page.eval_on_selector_all(".uas-nav [aria-current=page]", "els => els.length"), 1)
        self.assertFalse([k for k in page.evaluate("Object.keys(localStorage)") if k.startswith("htmx")])

    def test_inits_run_on_the_swapped_content(self):
        page = self.open("/tasks/")
        self.go(page, "/planning/")
        page.click("a[href='/planning/new/']")
        page.wait_for_selector("#uas-editor[open] form[data-dirty-guard]", timeout=4000)
        self.assertTrue(page.url.endswith("/planning/"))
        page.wait_for_load_state("networkidle")
        self.assertEqual(page.evaluate("window.__alive"), "yes")
        self.assertGreaterEqual(page.locator("input[data-date]").count() or 1, 1)
        self.assertEqual(page.locator("input[data-date][data-date-ready]").count(), page.locator("input[data-date]").count())

    def test_editor_save_repeat_discard_and_focus(self):
        page = self.open("/planning/?page=1", width=360)
        page.set_default_timeout(5000)
        trigger = page.locator("a[href='/planning/new/']").first
        trigger.click()
        editor = page.locator("#uas-editor[open]")
        editor.locator("[name=year]").fill("2031")
        editor.locator("[name=title_ar]").fill("خطة تجريبية")
        editor.locator("[data-add-another]").click()
        page.wait_for_selector("#main a[data-saved-link]")
        self.assertEqual(editor.locator("[name=title_ar]").input_value(), "")
        self.assertTrue(page.url.endswith("/planning/?page=1"))
        editor.locator("[name=title_ar]").fill("تعديل")
        page.keyboard.press("Escape")
        page.click("#uas-confirm [data-confirm-cancel]")
        self.assertEqual(editor.locator("[name=title_ar]").input_value(), "تعديل")
        page.keyboard.press("Escape")
        page.click("#uas-confirm [data-confirm-ok]")
        self.assertFalse(editor.count())
        self.assertTrue(trigger.evaluate("el => el === document.activeElement"))
        self.assertIn("خطة تجريبية", page.inner_text("#main"))
        self.assertEqual(page.evaluate("window.__alive"), "yes")

    # ما لا يُعزَّز
    def test_post_forms_stay_native(self):
        page = self.open("/planning/new/")
        self.assertEqual(page.evaluate("document.querySelector('#main form[method=post]').getAttribute('hx-boost')"), "false")

    def test_language_switch_stays_a_full_navigation(self):
        page = self.open("/tasks/")
        page.click(".uas-topbar__btn[lang='en']")
        page.wait_for_url("**/en/tasks/")
        page.wait_for_load_state("networkidle")
        self.assertIsNone(page.evaluate("window.__alive || null"), "تبديل اللغة عُزِّز وبقيت الصدفة بالعربية")
        self.assertEqual(page.evaluate("document.documentElement.lang"), "en")

    # ملاحظات Codex على PR #122
    def test_language_link_follows_the_new_page_in_both_directions(self):
        page = self.open("/tasks/")
        self.go(page, "/universe/")
        self.assertEqual(page.get_attribute(".uas-topbar__btn[lang]", "href"), "/en/universe/", "رابط English بقي يشير إلى الصفحة السابقة")
        page = self.open("/en/tasks/")
        self.go(page, "/en/universe/")
        self.assertEqual(page.get_attribute(".uas-topbar__btn[lang]", "href"), "/universe/", "رابط العربية بقي يشير إلى الصفحة السابقة")

    def test_more_sheet_closes_after_a_boosted_navigation_from_inside_it(self):
        page = self.open("/tasks/", width=390)
        page.click("#nav-more")
        self.assertTrue(page.locator("#uas-more").is_visible())
        page.click("#uas-more a[href='/universe/']")
        page.wait_for_url("**/universe/")
        page.wait_for_function("document.activeElement && document.activeElement.tagName === 'H1'", timeout=5000)
        self.assertFalse(page.locator("#uas-more").is_visible(), "الورقة بقيت مفتوحة فوق الصفحة الجديدة")
        self.assertEqual(page.evaluate("document.querySelector('#uas-more').open"), False)
        self.assertEqual(page.evaluate("window.__alive"), "yes")

    def test_results_retry_after_a_failed_filter_request_restores_the_results(self):
        """ملاحظة Codex على PR #122: إعادة المحاولة كانت ترث hx-select=#main فتُفرَّغ حاوية النتائج رغم نجاح الطلب."""
        page = self.open("/tasks/")
        state = {"n": 0}

        def handler(route):
            req = route.request
            if "status=" in req.url and req.headers.get("hx-request") and state["n"] == 0:
                state["n"] = 1
                route.fulfill(status=500, body="boom")
            else:
                route.continue_()

        page.route("**/tasks/?*", handler)
        page.select_option("select[name=status]", index=1)
        page.wait_for_selector("#tasks-results .alert-error button")
        page.click("#tasks-results .alert-error button")
        page.wait_for_function("!document.querySelector('#tasks-results .alert-error')", timeout=5000)
        page.wait_for_timeout(600)
        self.assertGreater(len(page.inner_text("#tasks-results").strip()), 0, "حاوية النتائج فرِّغت بعد إعادة المحاولة")

    # J-H
    def test_unsaved_form_asks_before_a_boosted_navigation(self):
        page = self.open("/planning/new/")
        page.fill("#main form input[type=number]", "2031")
        native = []
        page.on("dialog", lambda d: (native.append(d.message), d.dismiss()))
        page.click(".uas-nav a[href='/universe/']")
        page.wait_for_selector("#uas-confirm[open]", timeout=3000)
        self.assertEqual(native, [], "نافذة المتصفح الأصلية يجب ألا تظهر (التحذير داخل النظام)")
        page.click("#uas-confirm [data-confirm-cancel]")
        page.wait_for_timeout(300)
        self.assertIn("/planning/new/", page.url)

    def test_unsaved_form_navigation_proceeds_when_confirmed(self):
        page = self.open("/planning/new/")
        page.fill("#main form input[type=number]", "2031")
        page.click(".uas-nav a[href='/universe/']")
        page.wait_for_selector("#uas-confirm[open]", timeout=3000)
        page.click("#uas-confirm [data-confirm-ok]")
        page.wait_for_url("**/universe/")
        self.assertEqual(page.evaluate("window.__alive"), "yes")

    def test_clean_form_navigates_without_a_prompt(self):
        page = self.open("/planning/new/")
        messages = []
        page.on("dialog", lambda d: (messages.append(d.message), d.accept()))
        page.click(".uas-nav a[href='/universe/']")
        page.wait_for_url("**/universe/")
        self.assertEqual(messages, [])

    def test_a_removed_dirty_form_no_longer_blocks_leaving(self):
        page = self.open("/planning/new/")
        page.fill("#main form input[type=number]", "2031")
        page.click(".uas-nav a[href='/universe/']")
        page.wait_for_selector("#uas-confirm[open]", timeout=3000)
        page.click("#uas-confirm [data-confirm-ok]")
        page.wait_for_url("**/universe/")
        self.assertFalse(page.evaluate("UAS.hasUnsavedChanges()"))

    # J-I
    def test_expired_editor_open_shows_the_reason_outside_the_dialog(self):
        page = self.open("/planning/")
        UserSession.objects.filter(user=self.user).update(
            last_seen_at=timezone.now() - timedelta(minutes=settings.IDLE_SESSION_MINUTES + 1)
        )
        page.locator("a[href='/planning/new/']").first.click()
        page.wait_for_url("**/login/**", timeout=5000)
        self.assertIn("الخمول", page.inner_text("body"))
        self.assertIn("next=/planning/new/", page.url)
        self.assertFalse(page.locator("#uas-editor").count())

    def test_session_expiry_during_a_boosted_navigation_reaches_login_with_the_reason(self):
        page = self.open("/tasks/")
        UserSession.objects.filter(user=self.user).update(last_seen_at=timezone.now() - timedelta(minutes=settings.IDLE_SESSION_MINUTES + 1))
        page.click(".uas-nav a[href='/universe/']")
        page.wait_for_url("**/login/**")
        self.assertIn("الخمول", page.inner_text("body"))
        self.assertIn("next=/universe/", page.url)

    # J-J
    def test_error_pages_are_shown_in_full_not_swallowed(self):
        page = self.open("/tasks/")
        page.evaluate("""() => {
            const a = document.createElement('a'); a.id = 'dead'; a.href = '/no-such-page-xyz/'; a.textContent = 'x';
            document.getElementById('main').appendChild(a); htmx.process(a);
        }""")
        page.click("#dead")
        page.wait_for_url("**/no-such-page-xyz/")
        page.wait_for_load_state("networkidle")
        self.assertIn("الصفحة غير موجودة", page.inner_text("body"))
        self.assertIsNone(page.evaluate("window.__alive || null"), "الخطأ عُرض بجزء مبدَّل بدل صفحته الحقيقية")

    def test_forbidden_page_is_shown_in_full(self):
        user = account("boostj2", "auditee")
        ctx = self.new_context(width=1400, height=820, locale="ar", dark=False, cookies=[session_cookie(user, self.live_server_url)])
        page = ctx.new_page()
        page.goto(self.live_server_url + "/responses/my/", wait_until="networkidle")
        page.evaluate("""() => {
            const a = document.createElement('a'); a.id = 'deny'; a.href = '/audit-log/'; a.textContent = 'x';
            document.getElementById('main').appendChild(a); htmx.process(a);
        }""")
        page.click("#deny")
        page.wait_for_url("**/audit-log/")
        page.wait_for_load_state("networkidle")
        self.assertIn("غير مصرَّح", page.inner_text("body"))

    # J-K
    def test_no_page_snapshots_after_navigation_and_after_logout(self):
        page = self.open("/tasks/")
        self.go(page, "/universe/")
        page.evaluate("document.querySelector('.uas-nav form button[type=submit]').click()")
        page.wait_for_url("**/login/**")
        self.assertFalse([k for k in page.evaluate("Object.keys(localStorage)") if k.startswith("htmx")])


@FAST_HASHER
class InlineScriptReplacementTests(BrowserTestCase):
    """صفحة طلبات الصلاحية كانت تعتمد على <script> مضمَّن لا يُنفَّذ بعد تبديل معزَّز (allowScriptTags=false)."""

    def setUp(self):
        SeedRoles().handle()
        self.user = account("boostadm", "sysadmin")
        self.cookie = session_cookie(self.user, self.live_server_url)

    def test_request_type_toggles_fields_after_a_boosted_visit(self):
        page = self.new_context(width=1400, height=820, locale="ar", dark=False, cookies=[self.cookie]).new_page()
        page.goto(self.live_server_url + "/", wait_until="networkidle")
        page.evaluate("""() => {
            const a = document.createElement('a'); a.id = 'go'; a.href = '/admin/access-requests/'; a.textContent = 'x';
            document.getElementById('main').appendChild(a); htmx.process(a);
            window.__alive = 'yes';
        }""")
        page.click("#go")
        page.wait_for_url("**/admin/access-requests/")
        page.click("[data-inline-editor=access-form]")
        page.wait_for_selector("#uas-editor[open] select[name=request_type]")
        self.assertEqual(page.evaluate("window.__alive"), "yes", "الزيارة لم تكن معزَّزة")
        page.select_option("select[name=request_type]", "change_role")
        role_visible = page.locator("select[name=target_role]").is_visible()
        perm_visible = page.locator("select[name=target_permission]").is_visible()
        self.assertTrue(role_visible and not perm_visible, "حقل الدور لم يظهر بعد اختيار «تغيير دور» في زيارة معزَّزة")
        page.select_option("select[name=request_type]", "grant_permission")
        self.assertTrue(page.locator("select[name=target_permission]").is_visible())
        self.assertFalse(page.locator("select[name=target_role]").is_visible())
        page.select_option("select[name=request_type]", "revoke_permission")
        self.assertTrue(page.locator("select[name=target_permission]").is_visible())
        page.select_option("select[name=request_type]", "create_account")
        self.assertTrue(page.locator("select[name=target_role]").is_visible())
        self.assertTrue(page.locator("[name=target_email]").is_visible())
        self.assertFalse(page.locator("select[name=target_permission]").is_visible())
