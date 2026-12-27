"""إنشاء مهمة من واردها المكلِّف، وتحرير كتاب بدئها، ورفع تصنيف الوارد، في المتصفح (docs/specs/correspondence.md §8.3)."""
import tempfile

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.correspondence import outgoing
from apps.correspondence.commissions import NEUTRAL_REFERENCE
from apps.correspondence.models import Entry
from apps.correspondence.numbering import set_opening_number
from apps.correspondence.services import create_start_draft
from apps.engagements.models import Engagement
from tests.test_correspondence_outgoing import seen_now
from tests.ui.browser.audit import audit_counts, run_audit
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset

FIELD = "{مرجع_التكليف}"


@FAST_HASHER
@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class CommissionTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.demo = build_demo_dataset()
        self.head = self.demo.users["head1"]
        self.who = {"actor": self.head, "ip": "127.0.0.1"}
        set_opening_number("outgoing", 39, **self.who)
        self.received = Entry.objects.filter(direction="incoming", engagement=None).exclude(their_number="").exclude(classification="top_secret").first()

    def open(self, path, **options):
        page = self.new_page(cookies=[session_cookie(self.head, self.live_server_url)], **options)
        page.goto(self.live_server_url + path, wait_until="networkidle")
        return page

    def create(self, page):
        page.locator("a[data-editor][href*='kind=unscheduled']").first.click()
        form = page.locator("#uas-editor[open] form")
        form.locator("[name=engagement_year]").fill(str(timezone.localdate().year))
        form.locator("[name=title_ar]").fill("مهمة من واردها")
        for name in ("quarter", "division", "linked_entity", "engagement_type", "audit_method"):
            form.locator(f"select[name={name}]").select_option(index=1)
        form.locator("[name=objective]").fill("هدف")
        form.locator("[name=scope]").fill("نطاق")
        return form

    def test_create_from_the_incoming_then_raise_it(self):
        page = self.open(reverse("engagements:engagement_list"))
        form = self.create(page)
        submit = form.locator(".uas-formbar button[type=submit]")
        submit.click()
        form.get_by_text("مرجع التكليف إلزامي للمهمة غير المجدولة.").wait_for()  # النافذة باقية بما كُتب
        self.assertEqual(form.locator("[name=title_ar]").input_value(), "مهمة من واردها")
        form.locator("select[name=commission]").select_option(str(self.received.pk))
        submit.click()
        page.locator(".uas-head__title, h1", has_text="مهمة من واردها").first.wait_for()
        self.assertIn(self.received.their_number, page.locator("main").inner_text())
        engagement = Engagement.objects.get(title_ar="مهمة من واردها")

        Engagement.objects.filter(pk=engagement.pk).update(status="in_progress", started_at=timezone.now())
        letter = create_start_draft(engagement.pk, **self.who)
        for options in ({}, {"width": 390, "height": 844}, {"dark": True}):
            with self.subTest(options=options):
                editor = self.open(reverse("correspondence:letter_edit", args=[letter.pk]), **options)
                self.assertIn(FIELD, editor.locator("[name=body]").input_value())
                self.assertIn(self.received.their_number, editor.locator("main").inner_text())
                counts = audit_counts(run_audit(editor, mobile="width" in options))
                self.assertEqual({name: n for name, n in counts.items() if n}, {})

        page.goto(self.live_server_url + reverse("correspondence:entry_detail", args=[letter.pk]), wait_until="networkidle")
        page.locator(".uas-head__actions a[data-editor=wide]").first.click()
        dialog = page.locator("#uas-editor[open]")
        dialog.get_by_text("القوس المضعّف يُطبع قوساً واحداً.").wait_for()
        body = dialog.locator("[name=body]")
        body.fill(f"قوس {{{{نصي}}}} ومرجع {FIELD}.")
        dialog.locator(".uas-formbar button[type=submit]").click()
        page.locator("#uas-editor").wait_for(state="hidden")
        page.get_by_text("قوس {نصي} ومرجع").first.wait_for()
        self.assertIn(self.received.their_number, page.locator("main").inner_text())
        letter = Entry.objects.get(pk=letter.pk)
        reviewer = outgoing.eligible_reviewers(letter).first()  # من حرّر النص لا يعتمده وحده
        outgoing.submit(letter.pk, reviewer=reviewer, **seen_now(letter), **self.who)
        outgoing.review(letter.pk, **seen_now(letter), actor=reviewer, ip="127.0.0.1")
        outgoing.approve(letter.pk, **seen_now(letter), **self.who)

        page.goto(self.live_server_url + reverse("correspondence:entry_detail", args=[self.received.pk]), wait_until="networkidle")
        page.locator(".uas-menu > summary", has_text="المزيد").click()
        page.locator("details[name=entry-more] > summary", has_text="التصنيف").first.click()
        action = page.locator(f"form[action='{reverse('correspondence:entry_reclassify', args=[self.received.pk])}']")
        action.locator("[name=classification]").select_option("top_secret")
        action.locator("[name=circulation_scope]").select_option("limited_distribution")
        action.locator("button[type=submit]").click()
        page.get_by_text(Entry.objects.get(pk=letter.pk).reference).first.wait_for()
        self.assertEqual(Entry.objects.get(pk=letter.pk).classification, "top_secret")

        page.goto(self.live_server_url + reverse("engagements:engagement_detail", args=[engagement.pk]), wait_until="networkidle")
        text = page.locator("main").inner_text()
        self.assertIn(NEUTRAL_REFERENCE, text)
        self.assertNotIn(self.received.their_number, text)
