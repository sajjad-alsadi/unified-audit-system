"""النوافذ الموحّدة (tasks/plan-unified-dialogs.md): الهيكل، التأكيد، نوافذ العرض، وكلمة المرور والإنشاء داخل نافذة."""
import uuid
from io import BytesIO

from django.test import override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.engagements.tabs import tab_url
from apps.reports import distribution as distribution_service
from apps.reports.models import PeriodicReport, RecipientEntity, ReportType, ReportVersion
from tests.base import TEST_PASSWORD
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset

EDITOR = "#uas-editor[open]"
CONFIRM = "#uas-confirm[open]"
NEW_PASSWORD = "Dialog-Pass-2026!"
# إطار النافذة: الرأس والتذييل داخلها كاملان بعد التمرير، ولا محتوى ظاهراً أسفل التذييل
FRAME = """() => {
  const d = document.querySelector('#uas-editor'), b = d.querySelector('[data-editor-body]');
  b.scrollTop = b.scrollHeight / 2;
  const box = d.getBoundingClientRect(), head = d.querySelector('.uas-confirm__head').getBoundingClientRect();
  const foot = d.querySelector('.uas-formbar').getBoundingClientRect();
  return {width: box.width, scrolls: b.scrollHeight > b.clientHeight + 1,
    head: Math.abs(head.top - box.top), foot: Math.abs(box.bottom - foot.bottom),
    footWidth: Math.abs(box.width - foot.width), overflow: d.scrollWidth - d.clientWidth,
    inView: box.top >= -1 && box.bottom <= innerHeight + 1};
}"""


@FAST_HASHER
class DialogTests(BrowserTestCase):
    def setUp(self):
        self.demo = build_demo_dataset()

    def open_page(self, path, username="head1", width=1280, locale="ar", dark=False):
        cookie = session_cookie(self.demo.users[username], self.live_server_url)
        page = self.new_context(width=width, height=800, locale=locale, dark=dark, cookies=[cookie]).new_page()
        page.set_default_timeout(6000)
        page.goto(self.live_server_url + path, wait_until="networkidle")
        return page

    def open_dialog(self, page, selector):
        link = page.locator(selector).first
        if not link.is_visible():
            page.locator("details.uas-menu", has=page.locator(selector)).locator("summary").first.click()
        link.click()
        page.wait_for_selector(EDITOR)
        page.wait_for_timeout(250)

    def link(self, name, *args):
        return f"a[data-editor][href^='{reverse(name, args=args)}']"

    def test_head_and_footer_stay_put_while_the_body_scrolls(self):
        plan = reverse("planning:plan_detail", args=[self.demo.draft_plan.pk])
        engagement = self.demo.engagements[0]
        cases = [
            (plan, "a[data-editor=wide]", 896),
            (tab_url(engagement.pk, "tasks"), "a[data-editor][data-repeat]", 640),
            (reverse("accounts:profile"), self.link("accounts:password_change"), 480),
        ]
        for width, locale, dark in ((1280, "ar", False), (390, "en", True)):
            for path, selector, expected in cases:
                with self.subTest(path=path, width=width):
                    if locale == "en":
                        path, selector = "/en" + path, selector.replace("^='/", "^='/en/")
                    page = self.open_page(path, width=width, locale=locale, dark=dark)
                    self.open_dialog(page, selector)
                    frame = page.evaluate(FRAME)
                    self.assertLessEqual(max(frame["head"], frame["foot"], frame["footWidth"]), 2.5, frame)
                    self.assertLessEqual(frame["overflow"], 1, frame)
                    self.assertTrue(frame["inView"], frame)
                    self.assertAlmostEqual(frame["width"], expected if width > 640 else width, delta=1)
                    self.assertTrue(page.inner_text("#editor-title").strip())
                    page.close()

    def test_confirmation_asks_a_question_and_names_the_action(self):
        page = self.open_page(reverse("engagements:engagement_detail", args=[self.demo.engagements[0].pk]))
        page.evaluate("""() => { const f = document.createElement('form'); f.method = 'post'; f.id = 'probe';
          f.dataset.confirm = 'هل تريد إلغاء المهمة؟ لا يمكن التراجع.';
          f.innerHTML = '<button data-variant="destructive">إلغاء المهمة</button>'; document.querySelector('#main').append(f); }""")
        page.click("#probe button")
        page.wait_for_selector(CONFIRM)
        self.assertEqual(page.inner_text("#uas-confirm-text"), "هل تريد إلغاء المهمة؟")
        self.assertEqual(page.inner_text("#uas-confirm-note"), "لا يمكن التراجع.")
        ok = page.locator("#uas-confirm [data-confirm-ok]")
        self.assertEqual((ok.inner_text(), ok.get_attribute("data-variant")), ("إلغاء المهمة", "destructive"))
        self.assertEqual(page.inner_text("#uas-confirm [data-confirm-cancel]"), "تراجع")
        page.keyboard.press("Escape")
        page.evaluate("""() => { const f = document.querySelector('#probe'); f.dataset.confirm = 'هل تريد تفعيل الحساب؟';
          f.innerHTML = '<button data-variant="outline">تفعيل</button>'; }""")
        page.click("#probe button")
        page.wait_for_selector(CONFIRM)
        self.assertEqual((ok.inner_text(), ok.get_attribute("data-variant")), ("تفعيل", "primary"), "الأحمر للإجراء الهدّام وحده")
        self.assertFalse(page.is_visible("#uas-confirm-note"))

    def test_history_opens_an_event_in_place_and_returns_to_it(self):
        engagement = self.demo.engagements[0]
        AuditEvent.objects.create(pk=uuid.uuid4(), event_code="engagement_updated", username_snapshot="head1", object_type="Engagement",
                                  object_id=str(engagement.pk), detail={"field": "value"})
        page = self.open_page(reverse("engagements:engagement_detail", args=[engagement.pk]))
        before = page.url
        self.open_dialog(page, self.link("auditlog:object_history", "Engagement", engagement.pk))
        title = page.inner_text("#editor-title")
        page.locator(f"{EDITOR} td a[data-editor]").first.click()
        page.wait_for_function("t => document.querySelector('#editor-title').textContent !== t", arg=title)
        self.assertIn("المستخدم", page.inner_text(EDITOR))
        page.get_by_role("button", name="رجوع", exact=True).click()
        page.wait_for_function("t => document.querySelector('#editor-title').textContent === t", arg=title)
        page.keyboard.press("Escape")
        page.wait_for_selector(EDITOR, state="detached")
        self.assertEqual(page.url, before)
        self.assertTrue(page.evaluate("document.activeElement.matches('details.uas-menu > summary')"), "لم يعد التركيز إلى زر الفتح")

    def test_distribution_password_is_audited_once_and_leaves_no_trace(self):
        head = self.demo.users["head1"]
        report = PeriodicReport.objects.create(report_type=ReportType.QUARTERLY, period_year=2026, report_number=77, created_by=head)
        version = ReportVersion(report=report, version_no=1, created_by=head)
        version.file.save("v1.pdf", BytesIO(b"%PDF-1.4 test"), save=True)
        distribution, password = distribution_service.create_distribution(
            version=version, recipient_entity=RecipientEntity.COMPLIANCE, distributed_on="2026-01-01", channel="تسليم مباشر", created_by=head)
        page = self.open_page(reverse("reports:report_detail", args=[report.pk]))
        self.open_dialog(page, self.link("reports:distribution_password", distribution.pk))
        self.assertIn(password, page.inner_text(EDITOR))
        page.keyboard.press("Escape")
        page.wait_for_selector(EDITOR, state="detached")
        self.assertNotIn(password, page.content())
        self.assertEqual(AuditEvent.objects.filter(event_code="distribution_password_viewed").count(), 1)

    def change_password(self, page, old, new=NEW_PASSWORD):
        page.fill(f"{EDITOR} [name=old_password]", old)
        page.fill(f"{EDITOR} [name=new_password1]", new)
        page.fill(f"{EDITOR} [name=new_password2]", new)
        page.click(f"{EDITOR} .uas-formbar button[data-variant=primary]")

    def test_password_changes_inside_the_dialog_and_logout_still_works(self):
        page = self.open_page(reverse("accounts:profile"))
        self.open_dialog(page, self.link("accounts:password_change"))
        self.assertTrue(page.evaluate("document.activeElement.name === 'old_password'"), "كلمة المرور الحالية أول حقل")
        self.change_password(page, "wrong-password")
        page.wait_for_selector(f"{EDITOR} .errorlist")
        with page.expect_navigation():
            self.change_password(page, TEST_PASSWORD)
        self.assertEqual(page.url, self.live_server_url + reverse("accounts:profile"))
        self.assertTrue(User.objects.get(username="head1").check_password(NEW_PASSWORD))
        status = page.evaluate("""async () => { const f = document.querySelector('form[action*="logout"]');
          return (await fetch(f.action, {method: 'POST', body: new FormData(f)})).status; }""")
        self.assertEqual(status, 200, "رمز CSRF خارج #main بلي بعد التغيير")

    @override_settings(LOCKOUT_ATTEMPTS=1)
    def test_lockout_from_the_dialog_explains_itself_on_the_login_page(self):
        page = self.open_page(reverse("accounts:profile"))
        self.open_dialog(page, self.link("accounts:password_change"))
        with page.expect_navigation():
            self.change_password(page, "wrong-password")
        self.assertIn(reverse("accounts:login"), page.url)
        self.assertTrue(page.locator(".alert-error, [data-toast]").count(), "ضاعت رسالة القفل")

    def test_creation_goes_to_the_new_record_and_errors_stay_inside(self):
        page = self.open_page(reverse("reports:list"))
        self.open_dialog(page, self.link("reports:report_create"))
        page.select_option(f"{EDITOR} [name=report_type]", "engagement_results")
        page.click(f"{EDITOR} button[data-variant=primary]")
        page.wait_for_selector(f"{EDITOR} [aria-invalid=true], {EDITOR} .errorlist")
        self.assertEqual(page.input_value(f"{EDITOR} [name=report_type]"), "engagement_results", "ضاع اختيار النوع بعد الخطأ")
        page.select_option(f"{EDITOR} [name=engagement]", index=1)
        with page.expect_navigation():
            page.click(f"{EDITOR} button[data-variant=primary]")
        report = PeriodicReport.objects.order_by("-created_at").first()
        self.assertEqual(page.url, self.live_server_url + reverse("reports:report_detail", args=[report.pk]))

    def test_rejected_import_file_keeps_the_dialog_and_the_choice(self):
        page = self.open_page(reverse("txn_analysis:batch_list"))
        self.open_dialog(page, self.link("txn_analysis:import_create"))
        page.select_option(f"{EDITOR} [name=engagement]", index=1)
        chosen = page.input_value(f"{EDITOR} [name=engagement]")
        page.set_input_files(f"{EDITOR} [name=txn_file]", {"name": "x.csv", "mimeType": "text/csv", "buffer": b"\x00\x01bad"})
        page.click(f"{EDITOR} button[data-variant=primary]")
        page.wait_for_selector(f"{EDITOR} [data-editor-error]:not([hidden])")
        self.assertEqual(page.input_value(f"{EDITOR} [name=engagement]"), chosen)
        page.keyboard.press("Escape")
        page.wait_for_selector(CONFIRM)  # مُدخل غير محفوظ: تحذير قبل الإغلاق
        page.click("#uas-confirm [data-confirm-ok]")
        page.wait_for_selector(EDITOR, state="detached")

    def test_every_new_dialog_opens_from_its_list(self):
        engagement = self.demo.engagements[0]
        detail = reverse("engagements:engagement_detail", args=[engagement.pk])
        cases = [("head1", reverse("engagements:engagement_list"), "engagements:engagement_create", ()),
                 ("head1", detail, "sampling:run_create", (engagement.pk,)),
                 ("sys1", reverse("auditlog:list"), "auditlog:detail", None)]
        for username, path, name, args in cases:
            with self.subTest(name=name):
                AuditEvent.objects.create(pk=uuid.uuid4(), event_code="login_success", username_snapshot="sys1")
                page = self.open_page(path, username)
                selector = self.link(name, *args) if args is not None else "td a[data-editor]"
                self.open_dialog(page, selector)
                page.keyboard.press("Escape")
                page.wait_for_selector(EDITOR, state="detached")

    def test_engagement_edit_import_and_sample_succeed_from_their_dialogs(self):
        engagement = self.demo.engagements[0]
        type(engagement).objects.filter(pk=engagement.pk).update(status="planned")
        detail = reverse("engagements:engagement_detail", args=[engagement.pk])
        page = self.open_page(detail)
        self.open_dialog(page, self.link("engagements:engagement_edit", engagement.pk))
        page.fill(f"{EDITOR} [name=title_ar]", "عنوان معدّل من النافذة")
        page.click(f"{EDITOR} button[data-variant=primary]")
        page.wait_for_selector(EDITOR, state="detached")
        self.assertIn("عنوان معدّل من النافذة", page.inner_text("h1"))
        self.assertEqual(page.url, self.live_server_url + detail)

        self.open_dialog(page, self.link("txn_analysis:import_create"))
        page.select_option(f"{EDITOR} [name=engagement]", str(engagement.pk))
        rows = "seq,reference,occurred_at,amount,description\n1,T-1,2026-01-01 10:00,100,x\n"
        page.set_input_files(f"{EDITOR} [name=txn_file]", {"name": "t.csv", "mimeType": "text/csv", "buffer": rows.encode()})
        with page.expect_navigation():
            page.click(f"{EDITOR} button[data-variant=primary]")
        self.assertIn("/batches/", page.url)

        page.goto(self.live_server_url + detail, wait_until="networkidle")
        self.open_dialog(page, self.link("sampling:run_create", engagement.pk))
        refs = "item_ref\n" + "".join(f"A-{i}\n" for i in range(20))
        page.set_input_files(f"{EDITOR} [name=community_file]", {"name": "c.csv", "mimeType": "text/csv", "buffer": refs.encode()})
        for name, value in (("population_source", "النظام"), ("sample_size", "20"), ("confidence_level", "95"), ("margin_of_error", "5")):
            page.fill(f"{EDITOR} [name={name}]", value)
        with page.expect_navigation():
            page.click(f"{EDITOR} button[data-variant=primary]")
        self.assertNotIn("/new/", page.url)
        self.assertEqual(engagement.sampling_runs.count(), 1)
