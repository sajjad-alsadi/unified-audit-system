"""تبويب تفاصيل المهمة في المتصفح الحقيقي (P4-أ، PRD س5.2 بند 3، tasks/plan-ui-page-migration.md §3-D1).

التبويب روابط خادمية حقيقية؛ يمر بالتعزيز (بلا إعادة تحميل) ويحدّث المؤشر والرابط وزر الرجوع، ولا يكسر تخطيط الجوال ولا اتجاه RTL/LTR.
"""
from django.contrib.auth import get_user_model
from django.test import override_settings

from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.fixtures import build_demo_dataset

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
TABS = "nav.uas-tabs"


@FAST_HASHER
class DetailTabsJourneyTests(BrowserTestCase):
    def setUp(self):
        self.data = build_demo_dataset()
        self.engagement = self.data.engagements[0]
        self.cookie = session_cookie(get_user_model().objects.get(username="head1"), self.live_server_url)

    def open(self, tab="", width=1400, locale="ar"):
        prefix = "/en" if locale == "en" else ""
        suffix = f"?tab={tab}" if tab else ""
        page = self.new_context(width=width, height=820, locale=locale, dark=False, cookies=[self.cookie]).new_page()
        page.goto(f"{self.live_server_url}{prefix}/engagements/{self.engagement.pk}/{suffix}", wait_until="networkidle")
        page.evaluate("window.__alive = 'yes'")
        return page

    def current(self, page):
        return page.locator(f"{TABS} a[aria-current=page]").get_attribute("href").split("tab=")[-1]

    def test_clicking_a_tab_swaps_content_without_reloading(self):
        page = self.open()
        self.assertEqual(self.current(page), "overview")
        self.assertEqual(page.locator("#main h2", has_text="فريق المهمة").count(), 1)
        page.click(f"{TABS} a[href*='tab=workpapers']")
        page.wait_for_url("**tab=workpapers")
        page.wait_for_function("document.querySelector('nav.uas-tabs a[aria-current=page]').href.includes('workpapers')")
        self.assertEqual(page.evaluate("window.__alive"), "yes", "التبويب أعاد تحميل الصفحة كاملة")
        self.assertEqual(page.locator("#main h2", has_text="فريق المهمة").count(), 0)
        self.assertEqual(page.locator("#main h2#workpapers").count(), 1)
        self.assertEqual(page.locator(f"{TABS} a[aria-current=page]").count(), 1)

    def test_back_button_returns_to_the_previous_tab(self):
        page = self.open()
        page.click(f"{TABS} a[href*='tab=findings']")
        page.wait_for_url("**tab=findings")
        page.go_back()
        page.wait_for_function("!location.search.includes('tab=findings')")
        page.wait_for_function("document.querySelector('nav.uas-tabs a[aria-current=page]').href.includes('overview')", timeout=8000)
        self.assertEqual(self.current(page), "overview")
        self.assertEqual(page.locator("#main h2", has_text="فريق المهمة").count(), 1)

    def test_tab_state_survives_a_full_reload_and_a_shared_link(self):
        page = self.open(tab="tasks")
        self.assertEqual(self.current(page), "tasks")
        page.reload(wait_until="networkidle")
        self.assertEqual(self.current(page), "tasks")

    def test_unknown_tab_value_shows_the_overview_without_error(self):
        page = self.open(tab="%3Cscript%3E")
        self.assertEqual(self.current(page), "overview")
        self.assertEqual(page.locator("#main h2", has_text="فريق المهمة").count(), 1)

    def test_first_tab_sits_at_the_start_edge_in_rtl_and_ltr(self):
        rtl = self.open()
        first = rtl.locator(f"{TABS} li:first-child a").bounding_box()
        last = rtl.locator(f"{TABS} li:last-child a").bounding_box()
        self.assertGreater(first["x"], last["x"], "في RTL يبدأ التبويب الأول عند الحافة اليمنى")
        ltr = self.open(locale="en")
        first = ltr.locator(f"{TABS} li:first-child a").bounding_box()
        last = ltr.locator(f"{TABS} li:last-child a").bounding_box()
        self.assertLess(first["x"], last["x"], "في LTR يبدأ التبويب الأول عند الحافة اليسرى")

    def test_phone_width_has_no_page_overflow_and_the_bar_scrolls_itself(self):
        page = self.open(width=390)
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        self.assertLessEqual(overflow, 0, f"فيض أفقي في الصفحة بسبب شريط التبويب: {overflow}px")

    def test_keyboard_focus_ring_is_visible_on_a_tab(self):
        page = self.open()
        page.focus(f"{TABS} a[href*='tab=program']")
        page.keyboard.press("Tab")
        page.keyboard.press("Shift+Tab")
        outline = page.evaluate(
            "(() => { const s = getComputedStyle(document.activeElement); return s.outlineStyle + '|' + s.outlineWidth; })()"
        )
        self.assertNotIn("none", outline, f"لا حلقة تركيز للتبويب: {outline}")
