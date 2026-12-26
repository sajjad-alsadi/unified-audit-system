"""تبويب تفاصيل المهمة في المتصفح الحقيقي (P4-أ، PRD س5.2 بند 3، tasks/plan-ui-page-migration.md §3-D1).

التبويب روابط خادمية حقيقية؛ يمر بالتعزيز (بلا إعادة تحميل) ويحدّث المؤشر والرابط وزر الرجوع، ولا يكسر تخطيط الجوال ولا اتجاه RTL/LTR.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from apps.correspondence import outgoing
from apps.correspondence.models import Entry
from apps.correspondence.numbering import set_opening_number
from apps.correspondence.services import create_start_draft, engagement_cancelled
from apps.engagements.models import EngagementMember
from tests.ui.browser.audit import audit_counts, run_audit
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.fixtures import build_demo_dataset

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
TABS = "nav.uas-tabnav"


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
        page.wait_for_function("document.querySelector('nav.uas-tabnav a[aria-current=page]').href.includes('workpapers')")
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
        page.wait_for_function("document.querySelector('nav.uas-tabnav a[aria-current=page]').href.includes('overview')", timeout=8000)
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

    def test_phone_width_has_no_page_overflow_and_the_bar_wraps(self):
        page = self.open(width=390)
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        self.assertLessEqual(overflow, 0, f"فيض أفقي في الصفحة بسبب شريط التبويب: {overflow}px")

    def test_letters_tab_with_a_draft_and_with_the_create_button(self):
        with_letter = self.data.start_letter.engagement
        without = type(with_letter).objects.filter(status="in_progress").exclude(pk=with_letter.pk).order_by("sequence").first()
        type(without).objects.filter(pk=without.pk).update(started_at=timezone.now())
        for self.engagement in (with_letter, without):
            for width in (1400, 390):
                with self.subTest(has_letter=self.engagement == with_letter, width=width):
                    page = self.open(tab="letters", width=width)
                    self.assertEqual(self.current(page), "letters")
                    self.assertEqual(page.locator("#main table").count(), int(self.engagement == with_letter))
                    self.assertEqual(page.locator("form[action$='/start/'] button").count(), int(self.engagement == without))
                    self.assertClean(page, width)
        page.click("form[action$='/start/'] button")
        page.wait_for_selector(".uas-stepper")
        self.assertIn("كتاب بدء", page.inner_text("h1"))

    def assertClean(self, page, width):
        counts = audit_counts(run_audit(page, mobile=width < 700, axe=True))
        layout = ("page_overflow_x", "clipped_text", "overlap", "touch_target_small")
        self.assertEqual([name for name in counts if name.startswith("axe:") or name in layout], [], counts)

    def test_cancelled_engagement_with_its_letters(self):
        """مسودة بدء بقيت فتحذفها «أعد المحاولة»، ثم مهمة لها كتاب إلغاء يُكمل من تنبيهها."""
        head = self.data.users["head1"]
        who = {"actor": head, "ip": "127.0.0.1"}
        engagements = type(self.engagement).objects
        self.engagement = self.data.start_letter.engagement
        other = engagements.filter(status="in_progress").exclude(pk=self.engagement.pk).order_by("sequence").first()
        engagements.filter(pk=self.engagement.pk).update(status="cancelled", cancelled_reason="سبب تجريبي")
        for width in (1400, 390):
            with self.subTest("leftover", width=width):
                page = self.open(tab="letters", width=width)
                self.assertClean(page, width)
        page.click("form[action$='/cancelled/'] button")
        page.wait_for_selector("[data-toast]")
        self.assertEqual(page.locator("form[action$='/cancelled/']").count(), 0)

        self.engagement = other
        engagements.filter(pk=other.pk).update(started_at=timezone.now())
        set_opening_number("outgoing", 39, **who)
        start = create_start_draft(other.pk, **who)
        for step in (outgoing.submit, outgoing.approve):
            step(start.pk, seen_fingerprint=outgoing.content_fingerprint(Entry.objects.get(pk=start.pk)), **who)
        engagements.filter(pk=other.pk).update(status="cancelled", cancelled_reason="سبب تجريبي")
        engagement_cancelled(other.pk, **who)
        for tab in ("", "letters"):
            for width in (1400, 390):
                with self.subTest("notice", tab=tab, width=width):
                    page = self.open(tab=tab, width=width)
                    self.assertClean(page, width)
        page.click("#main .alert a")
        page.wait_for_selector(".uas-stepper")
        self.assertIn("بصياغتك", page.inner_text("#main"))
        self.assertClean(page, 390)

    def test_refill_asks_before_it_replaces_the_text(self):
        page = self.open()
        page.goto(f"{self.live_server_url}/correspondence/{self.data.start_letter.pk}/", wait_until="networkidle")
        extra = "نرجو تسمية من يمثّل القسم أمام الفريق."
        button = page.locator("form[action$='/refill/'] button")
        button.click()
        page.wait_for_selector("dialog[open]")
        page.click("dialog[open] [data-confirm-cancel]")
        self.assertIn(extra, page.inner_text("#main"))
        button.click()
        page.wait_for_selector("dialog[open]")
        page.click("dialog[open] [data-confirm-ok]")
        page.wait_for_function("text => !document.querySelector('#main').innerText.includes(text)", arg=extra)
        self.assertEqual(button.count(), 0)

    def test_keyboard_focus_ring_is_visible_on_a_tab(self):
        page = self.open()
        page.focus(f"{TABS} a[href*='tab=program']")
        page.keyboard.press("Tab")
        page.keyboard.press("Shift+Tab")
        outline = page.evaluate(
            "(() => { const s = getComputedStyle(document.activeElement); return s.outlineStyle + '|' + s.outlineWidth; })()"
        )
        self.assertNotIn("none", outline, f"لا حلقة تركيز للتبويب: {outline}")


@FAST_HASHER
class EvidenceReportTabsJourneyTests(BrowserTestCase):
    """تبويبا «الأدلة» و«التقرير» (tasks/plan-engagement-tabs-evidence-report.md): تنقل حقيقي وتخطيط الجوال وإمكانية الوصول."""

    def setUp(self):
        from apps.findings.models import Finding
        from apps.reports.models import PeriodicReport
        from apps.responses.models import ManagementResponse, ResponseAttachment
        from apps.workpapers.models import EvidenceFile, Workpaper

        self.data = build_demo_dataset()
        self.engagement = self.data.engagements[0]
        head = get_user_model().objects.get(username="head1")
        client = self.data.users["client1"]
        self.cookie = session_cookie(head, self.live_server_url)
        paper = Workpaper.objects.filter(procedure__work_program__engagement=self.engagement).first()
        if paper is None:
            self.skipTest("لا ورقة عمل في مهمة البيانات الاصطناعية")
        EvidenceFile.objects.create(
            workpaper=paper, file="evidence/e.pdf", original_filename="دليل-طويل-الاسم-" + "س" * 40 + ".pdf", content_type="application/pdf",
            size_bytes=4096, sha256="a" * 64, pan_attestation=True, uploaded_by=head,
        )
        finding = Finding.objects.filter(engagement=self.engagement).first()
        Finding.objects.filter(pk=finding.pk).update(status="awaiting_response")
        finding.refresh_from_db()
        response = ManagementResponse.objects.create(
            finding=finding, version=1, stance="agree", processing_plan="خطة", target_date=timezone.localdate() + timedelta(days=30),
            response_deadline=timezone.now() + timedelta(days=3), submitted_by=client,
        )
        ResponseAttachment.objects.create(
            response=response, file="attachments/a.pdf", original_name="مرفق-رد.pdf", content_type="application/pdf",
            size_bytes=2048, sha256="b" * 64, uploaded_by=client,
        )
        PeriodicReport.objects.create(
            report_type="engagement_results", engagement=self.engagement, period_year=2026, report_number=901, created_by=head
        )

    def open(self, query, width=1400):
        page = self.new_context(width=width, height=820, locale="ar", dark=False, cookies=[self.cookie]).new_page()
        page.goto(f"{self.live_server_url}/engagements/{self.engagement.pk}/?{query}", wait_until="networkidle")
        page.evaluate("window.__alive = 'yes'")
        return page

    def test_new_tabs_swap_without_reloading_and_follow_the_nav_state(self):
        page = self.open("")
        for tab in ("evidence", "report"):
            page.click(f"{TABS} a[href*='tab={tab}']")
            page.wait_for_function(f"document.querySelector('nav.uas-tabnav a[aria-current=page]').href.includes('tab={tab}')")
            self.assertEqual(page.evaluate("window.__alive"), "yes", "إعادة تحميل كاملة بدل التبديل المعزَّز")
        self.assertGreater(page.locator("#main table").count(), 0, "لا جدول تقارير")

    def test_evidence_source_switch_shows_each_sources_rows(self):
        page = self.open("tab=evidence")
        self.assertIn("دليل-طويل-الاسم", page.inner_text("#main table"))
        page.click(".uas-tabs a[href*='src=responses']")
        page.wait_for_function("document.querySelector('#main table').innerText.includes('مرفق-رد.pdf')")
        self.assertEqual(page.evaluate("window.__alive"), "yes")

    def test_new_tabs_have_no_overflow_or_accessibility_regressions_on_desktop_and_mobile(self):
        for query in ("tab=evidence&src=workpapers", "tab=evidence&src=responses", "tab=report"):
            for width in (1400, 390):
                with self.subTest(query=query, width=width):
                    page = self.open(query, width=width)
                    overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                    self.assertLessEqual(overflow, 0, f"فيض أفقي {overflow}px")
                    counts = audit_counts(run_audit(page, mobile=width < 700, axe=True))
                    for check in ("page_overflow_x", "clipped_text", "overlap", "touch_target_small"):
                        self.assertNotIn(check, counts, f"{check}: {counts}")
                    self.assertEqual([c for c in counts if c.startswith("axe:")], [], f"مخالفات axe: {counts}")

    def test_names_of_several_preparers_wrap_inside_their_cell(self):
        """بلا تمرير أفقي للجدول على سطح المكتب، وسطراً متصلاً لا أعمدة ضيقة في بطاقة الجوال."""
        for user in get_user_model().objects.filter(role__code="auditor")[:3]:
            EngagementMember.objects.get_or_create(engagement=self.engagement, user=user)
        for width in (1280, 390):
            with self.subTest(width=width):
                page = self.open("tab=report", width=width)
                self.assertGreater(page.locator("#main td:last-child bdi").count(), 2)
                hidden = page.evaluate("(() => { const w = document.querySelector('#main .uas-tablewrap'); return w.scrollWidth - w.clientWidth; })()")
                self.assertLessEqual(hidden, 0, f"أسماء خارج الجدول {hidden}px")
                # خلية البطاقة flex: اسم هو ابنها المباشر يصير عموداً ضيقاً
                shown = page.evaluate("[...document.querySelectorAll('#main td:last-child bdi')].map(b => getComputedStyle(b).display)")
                self.assertEqual(set(shown), {"inline"})
