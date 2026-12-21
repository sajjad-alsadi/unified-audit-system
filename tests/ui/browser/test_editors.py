"""رحلات النوافذ على صفحات التطبيق الحقيقية باستخدام بيانات تجريبية."""
from django.urls import reverse

from apps.engagements.tabs import tab_url
from apps.periodic_review.models import Advance
from apps.planning.models import AnnualPlan
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset


@FAST_HASHER
class EditorJourneyTests(BrowserTestCase):
    def setUp(self):
        self.demo = build_demo_dataset()

    def browser_page(self, username, locale="ar"):
        cookie = session_cookie(self.demo.users[username], self.live_server_url)
        page = self.new_page(width=390 if locale == "en" else 1320, height=810,
                             locale=locale, dark=locale == "en", cookies=[cookie])
        page.set_default_timeout(6000)
        self.errors = []
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        return page

    def open_editor(self, page, path, selector):
        page.goto(self.live_server_url + path, wait_until="networkidle")
        before = page.url
        page.locator(selector).first.click()
        editor = page.locator("#uas-editor[open]")
        editor.wait_for()
        self.assertEqual(page.url, before)
        self.assertTrue(editor.evaluate("d => d.contains(document.activeElement) && d.scrollWidth <= d.clientWidth + 1"))
        self.assertFalse(self.errors)
        return editor

    def test_administration_and_settings_in_english(self):
        page = self.browser_page("sys1", "en")
        for name, selector in [
            ("accounts:admin_users", "a[data-editor]"),
            ("accounts:admin_access_requests", "[data-inline-editor]"),
            ("app_settings:page", "[data-inline-editor]"),
        ]:
            with self.subTest(name=name):
                editor = self.open_editor(page, "/en" + reverse(name), selector)
                self.assertEqual(editor.locator("form").count(), 1)
                self.assertTrue(editor.locator("form").get_attribute("action").startswith("/en/"))
                page.keyboard.press("Escape")
                editor.wait_for(state="hidden")

    def test_planning_universe_and_finance(self):
        page = self.browser_page("head1")
        for name, args in [
            ("planning:plan_detail", [self.demo.draft_plan.pk]),
            ("universe:entity_list", []),
            ("universe:entity_detail", [self.demo.entities[0].pk]),
            ("periodic_review:list", []),
            ("periodic_review:entries", []),
            ("periodic_review:advances", []),
        ]:
            with self.subTest(name=name):
                editor = self.open_editor(page, reverse(name, args=args), "a[data-editor]")
                page.keyboard.press("Escape")
                editor.wait_for(state="hidden")

    def test_task_save_updates_tab_and_date_widget(self):
        page = self.browser_page("head1")
        engagement = self.demo.engagements[0]
        path = tab_url(engagement.pk, "tasks")
        editor = self.open_editor(page, path, "a[data-editor][data-repeat]")
        editor.locator("[name=title_ar]").fill("مهمة تجريبية مضافة")
        editor.locator("[name=assignee]").select_option(index=1)
        editor.locator("[name=due_date]").fill("2030/01/10")
        editor.locator("button[data-variant=primary]").click()
        editor.wait_for(state="hidden")
        self.assertEqual(page.url, self.live_server_url + path)
        self.assertIn("مهمة تجريبية مضافة", page.inner_text("#main"))
        self.assertEqual(engagement.tasks.filter(title_ar="مهمة تجريبية مضافة").count(), 1)
        task = engagement.tasks.get(title_ar="مهمة تجريبية مضافة")
        edit = reverse("tasks:task_edit", args=[task.pk])
        page.locator(f'a[href="{edit}"]').click()
        editor.locator("[name=title_ar]").fill("عنوان المهمة المعدل")
        editor.locator("button[data-variant=primary]").click()
        editor.wait_for(state="hidden")
        task.refresh_from_db()
        self.assertEqual(task.title_ar, "عنوان المهمة المعدل")
        self.assertEqual(page.url, self.live_server_url + path)
        self.assertFalse(self.errors)

    def test_wide_forms_and_advance_actions(self):
        page = self.browser_page("head1")
        detail = reverse("periodic_review:advance", args=[Advance.objects.get().pk])
        for path, selector in [
            (reverse("planning:plan_detail", args=[self.demo.plan.pk]), "a[data-editor=wide][data-repeat]"),
            (reverse("planning:plan_detail", args=[self.demo.plan.pk]), "a[data-editor=wide]:not([data-repeat])"),
            (reverse("universe:entity_detail", args=[self.demo.entities[0].pk]), "a[data-editor=wide]"),
            (reverse("periodic_review:list"), "#review-results a[data-editor]"),
            *[(detail, f'a[href$="/{action}/"]') for action in ("review", "note", "settle")],
        ]:
            with self.subTest(path=path, selector=selector):
                editor = self.open_editor(page, path, selector)
                editor.locator("[data-editor-close]").click()
                editor.wait_for(state="hidden")

    def test_transaction_menu_preserves_filter_and_focus(self):
        page = self.browser_page("head1")
        path = reverse("periodic_review:transactions") + "?q=demo"
        page.goto(self.live_server_url + path, wait_until="networkidle")
        page.click("#register-add")
        page.locator(".finance-menu a").first.click()
        editor = page.locator("#uas-editor[open]")
        editor.wait_for()
        self.assertIn("q=demo", editor.locator("form").get_attribute("action"))
        editor.locator("[data-editor-cancel]").click()
        self.assertEqual(page.url, self.live_server_url + path)
        self.assertTrue(page.locator("#register-add").evaluate("el => el === document.activeElement"))

    def test_recommendation_edit_keeps_the_separate_draft(self):
        page = self.browser_page("aud1")
        path = reverse("findings:finding_detail", args=[self.demo.edit_finding.pk])
        page.goto(self.live_server_url + path, wait_until="networkidle")
        draft = page.locator("#id_title_ar")
        draft.fill("توصية لم تكتمل")
        page.locator("a[data-editor]").first.click()
        editor = page.locator("#uas-editor[open]")
        editor.wait_for()
        self.assertEqual(draft.count(), 1)
        editor.locator("[name=title_ar]").fill("توصية محررة")
        editor.locator("button[data-variant=primary]").click()
        editor.wait_for(state="hidden")
        self.assertEqual(draft.input_value(), "توصية لم تكتمل")
        self.assertIn("توصية محررة", page.inner_text("#main"))

    def test_editor_activity_resets_idle_warning_only_on_success(self):
        page = self.browser_page("head1")
        page.clock.install()
        url = self.live_server_url + reverse("planning:plan_list")
        page.goto(url, wait_until="networkidle")
        banner = page.locator("#uas-session-banner")

        def reach_warning():
            page.clock.fast_forward((13 * 60 + 16) * 1000)
            self.assertFalse(banner.evaluate("el => el.hidden"))

        reach_warning()
        page.locator("a[data-editor]").first.click()
        editor = page.locator("#uas-editor[open]")
        editor.wait_for()
        self.assertTrue(banner.evaluate("el => el.hidden"))
        reach_warning()
        editor.locator("[name=year]").fill("2034")
        editor.locator("[name=title_ar]").fill("خطة تجريبية")
        submit = editor.locator("button[data-variant=primary]")
        page.route("**/planning/new/", lambda route: route.fulfill(status=503), times=1)
        submit.click()
        editor.locator("[data-editor-error]").wait_for()
        self.assertFalse(banner.evaluate("el => el.hidden"))

        # أوقف جلب القائمة مؤقتاً لتمييز أثر الحفظ عن أثر تحديث القائمة.
        pending = []
        page.route(url, lambda route: pending.append(route), times=1)
        with page.expect_request(url):
            submit.click()
        self.assertTrue(banner.evaluate("el => el.hidden"))
        reach_warning()
        pending[0].continue_()
        editor.wait_for(state="hidden")
        self.assertTrue(banner.evaluate("el => el.hidden"))
        self.assertEqual(page.url, url)

    def test_validation_and_retry_without_duplicate_save(self):
        page = self.browser_page("head1")
        editor = self.open_editor(page, reverse("planning:plan_list"), "a[data-editor]")
        title = editor.locator("[name=title_ar]")
        year = editor.locator("[name=year]")
        year.fill(str(self.demo.plan.year))
        title.fill("خطة تجربة التحقق")
        submit = editor.locator("button[data-variant=primary]")
        submit.click()
        editor.locator(".errorlist").first.wait_for()
        self.assertEqual(title.input_value(), "خطة تجربة التحقق")
        self.assertTrue(year.evaluate("el => el === document.activeElement"))
        year.fill("2033")
        page.route("**/planning/new/", lambda route: route.abort(), times=1)
        submit.click()
        editor.locator("[data-editor-error]").wait_for()
        self.assertEqual(title.input_value(), "خطة تجربة التحقق")
        submit.evaluate("el => {el.form.requestSubmit(el); el.form.requestSubmit(el)}")
        editor.wait_for(state="hidden")
        self.assertIn("خطة تجربة التحقق", page.inner_text("#main"))
        self.assertEqual(AnnualPlan.objects.filter(year=2033).count(), 1)
