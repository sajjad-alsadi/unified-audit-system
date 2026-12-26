"""دورة الكتاب الصادر في المتصفح: الاعتماد بالضغط المطوّل، ثم الرقم البارز ورفع النسخة الموقّعة من زر الرأس."""
import tempfile

from django.test import override_settings
from django.urls import reverse

from apps.correspondence import outgoing
from apps.correspondence.models import Entry, Status
from apps.correspondence.numbering import set_opening_number
from tests.test_correspondence_files import pdf_bytes
from tests.test_correspondence_outgoing import letter_data, other_pdf
from tests.ui.browser.audit import audit_counts, run_audit
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset


@FAST_HASHER
@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class LetterCycleTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.users = build_demo_dataset().users
        self.head, author = self.users["head1"], self.users["aud1"]
        set_opening_number("outgoing", 39, actor=self.head, ip="127.0.0.1")
        who = {"actor": author, "ip": "127.0.0.1"}
        self.entry = outgoing.create_ready(letter_data(), other_pdf(), pan_attestation=True, **who)
        outgoing.submit(self.entry.pk, seen_fingerprint=outgoing.content_fingerprint(self.entry), **who)

    def open(self, **options):
        page = self.new_page(cookies=[session_cookie(self.head, self.live_server_url)], **options)
        page.goto(self.live_server_url + reverse("correspondence:entry_detail", args=[self.entry.pk]), wait_until="networkidle")
        return page

    def assertStatus(self, status):
        self.assertEqual(Entry.objects.get(pk=self.entry.pk).status, status)

    def hold(self, page, milliseconds):
        page.locator("form[data-hold-confirm] button[data-variant=primary]").hover()
        page.mouse.down()
        page.wait_for_timeout(milliseconds)

    def test_approve_by_holding_then_upload_the_signed_copy(self):
        for width in (1280, 390):
            page = self.open(width=width)
            self.hold(page, 500)
            hint = page.locator(".uas-hold__hint.is-holding")
            self.assertEqual(hint.count(), 1, width)
            self.assertIn("لا يمكن التراجع عنه", hint.inner_text())
            box = hint.bounding_box()
            self.assertTrue(box["x"] >= 0 and box["x"] + box["width"] <= width, box)
            page.mouse.up()  # رفع الإصبع قبل تمامه يلغيه
            self.assertStatus(Status.PENDING)
        page = self.open()
        self.hold(page, 1600)
        page.mouse.up()
        page.locator(".uas-kpis").wait_for()
        self.assertIn("4/1/40", page.locator(".uas-kpis").inner_text())
        self.assertStatus(Status.APPROVED)

        for options in ({}, {"width": 390, "height": 844}, {"dark": True}):
            with self.subTest(options=options):
                self.assertEqual({name: n for name, n in audit_counts(run_audit(self.open(**options), mobile="width" in options)).items() if n}, {})

        panel, button = page.locator("#upload-signed"), page.locator(".uas-head__actions [data-discloses]")
        self.assertFalse(panel.is_visible())
        button.click()
        self.assertEqual(page.evaluate("document.activeElement.name"), "file")
        panel.locator("[name=file]").set_input_files({"name": "signed.pdf", "mimeType": "application/pdf", "buffer": pdf_bytes()})
        panel.locator("[name=match_attested]").check()
        panel.locator("[name=pan_attestation]").check()
        panel.locator("button[type=submit]").click()
        page.get_by_text("رُفعت النسخة الموقّعة.").first.wait_for()
        self.assertStatus(Status.ISSUED)

    def test_dialog_shows_a_replacement_with_the_same_name(self):
        for width in (1280, 390):
            page = self.open(width=width)
            page.locator(".uas-head__actions a[data-editor=wide]").click()
            form = page.locator("#uas-editor[open] form")
            form.locator("[name=subject]").fill("ما كتبته")
            outgoing.update_draft(
                self.entry.pk, letter_data(), actor=self.head, ip="127.0.0.1", upload=other_pdf(), pan_attestation=True,
                seen_fingerprint=outgoing.content_fingerprint(Entry.objects.get(pk=self.entry.pk)),
            )
            form.locator(".uas-formbar button[type=submit]").click()
            with self.subTest(width=width):
                form.get_by_text("أُضيف بعد فتح الصفحة").wait_for()
                edges = form.evaluate("""form => {
                    const start = node => { const range = document.createRange(); range.selectNodeContents(node); return Math.round(range.getBoundingClientRect().right); };
                    return [form.querySelector(".card h2"), form.querySelector("legend")].map(start);
                }""")
                self.assertEqual(edges[0], edges[1])  # العنوانان من حافة واحدة
                # المعاينة فوق نافذة التعديل، وإغلاقها يعيد إليها بما كُتب
                form.locator("[data-preview-url]").click()
                page.locator("#uas-preview[open] iframe").wait_for()
                page.locator("#uas-preview [data-preview-close]").click()
                self.assertFalse(page.locator("#uas-preview").is_visible())
                self.assertEqual(form.locator("[name=subject]").input_value(), "ما كتبته")

    def test_cancel_consequence_stands_under_its_button(self):
        seen = outgoing.content_fingerprint(Entry.objects.get(pk=self.entry.pk))
        outgoing.approve(self.entry.pk, seen_fingerprint=seen, actor=self.head, ip="127.0.0.1")
        for width in (1280, 390):
            with self.subTest(width=width):
                page = self.open(width=width)
                page.locator(".uas-head__actions .uas-menu>summary[data-variant=destructive]").click()
                button = page.locator(".uas-menu form[data-hold-confirm] button")
                before = button.bounding_box()
                button.hover()
                page.mouse.down()
                page.wait_for_timeout(500)
                hint = page.locator(".uas-hold__hint.is-holding").bounding_box()
                held = button.bounding_box()  # الزر لا يتحرك من تحت المؤشر، عدا بكسل الضغط
                self.assertLessEqual(max(abs(held["x"] - before["x"]), abs(held["y"] - before["y"])), 1)
                self.assertGreaterEqual(hint["y"], before["y"] + before["height"])
                page.mouse.up()

    def test_dialog_edit_on_a_stale_letter_keeps_the_text(self):
        page = self.open()
        page.locator(".uas-head__actions a[data-editor=wide]").click()
        form = page.locator("#uas-editor[open] form")
        form.locator("[name=subject]").fill("ما كتبته")
        outgoing.update_draft(
            self.entry.pk, letter_data(subject="موضوع أحدث"), actor=self.head, ip="127.0.0.1",
            seen_fingerprint=outgoing.content_fingerprint(Entry.objects.get(pk=self.entry.pk)),
        )
        form.locator(".uas-formbar button[type=submit]").click()
        page.locator("#uas-editor").get_by_text("موضوع أحدث").wait_for()
        self.assertEqual(form.locator("[name=subject]").input_value(), "ما كتبته")
        form.locator(".uas-formbar button[type=submit]").click()
        page.locator("#uas-editor").wait_for(state="hidden")
        self.assertEqual(Entry.objects.get(pk=self.entry.pk).subject, "ما كتبته")
