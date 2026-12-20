"""نافذة معاينة المستندات داخل النظام في المتصفح الحقيقي (tasks/plan-document-preview.md §5).

يُختبر ما يمكن آلياً: فتح النافذة، عرض الصورة فعلاً (`naturalWidth>0`)، تحميل النص داخل `<iframe>` بالمصدر الصحيح، الإغلاق بـEsc وبالزر وإعادة التركيز،
تفريغ المحتوى عند الإغلاق، RTL وLTR، والجوال بلا فيض. رسم PDF الفعلي **لا يُختبر** (Chromium الآلي بلا عارض PDF): يُتحقَّق منه يدوياً من المالك.
"""
import shutil
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import override_settings

from apps.workpapers.models import EvidenceFile, Workpaper

from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.fixtures import build_demo_dataset

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])

# صورة PNG 1x1 صالحة
PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc0f01f0005000201a52a1eef0000000049454e44ae426082"
)


@FAST_HASHER
class DocumentPreviewJourneyTests(BrowserTestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp(prefix="preview-ui-")
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        self.data = build_demo_dataset()
        self.user = get_user_model().objects.get(username="head1")
        self.workpaper = Workpaper.objects.filter(is_deleted=False).order_by("created_at").first()
        self.image = self._evidence("صورة-الدليل.png", PNG_1X1, "image/png")
        self.text = self._evidence("ملاحظات.txt", "سطر عربي للمعاينة\nline two".encode("utf-8"), "text/plain")
        self.office = self._evidence("محضر.docx", b"PK\x03\x04docx", "application/octet-stream")
        self.cookie = session_cookie(self.user, self.live_server_url)

    def _evidence(self, name, data, ctype):
        evidence = EvidenceFile(
            workpaper=self.workpaper, original_filename=name, content_type=ctype, size_bytes=len(data),
            sha256="c" * 64, pan_attestation=True, uploaded_by=self.user,
        )
        evidence.file.save(name, ContentFile(data), save=False)
        evidence.save()
        return evidence

    def open(self, locale="ar", width=1400):
        prefix = "/en" if locale == "en" else ""
        page = self.new_context(width=width, height=820, locale=locale, dark=False, cookies=[self.cookie]).new_page()
        page.goto(f"{self.live_server_url}{prefix}/workpapers/{self.workpaper.pk}/", wait_until="networkidle")
        return page

    def button(self, page, evidence):
        return page.locator(f"[data-preview-url$='/evidence/{evidence.pk}/preview/']")

    def test_image_opens_in_the_dialog_and_actually_renders(self):
        for locale in ("ar", "en"):
            with self.subTest(locale=locale):
                page = self.open(locale)
                native = []
                page.on("dialog", lambda d: (native.append(d.message), d.dismiss()))
                self.button(page, self.image).click()
                page.wait_for_selector("#uas-preview[open]", timeout=3000)
                self.assertEqual(page.inner_text("#uas-preview-title").strip(), "صورة-الدليل.png")
                page.wait_for_function("(() => { const i = document.querySelector('#uas-preview img'); return i && i.complete && i.naturalWidth > 0; })()", timeout=5000)
                self.assertEqual(native, [], "المعاينة داخل النظام لا بنافذة المتصفح")
                self.assertTrue(page.evaluate("document.activeElement.matches('[data-preview-close]')"), "التركيز على زر الإغلاق")
                href = page.get_attribute("#uas-preview [data-preview-download-link]", "href")
                self.assertIn(f"/evidence/{self.image.pk}/download/", href)

    def test_text_loads_in_an_iframe_from_the_preview_url(self):
        page = self.open()
        self.button(page, self.text).click()
        page.wait_for_selector("#uas-preview[open] iframe", timeout=3000)
        src = page.get_attribute("#uas-preview iframe", "src")
        self.assertTrue(src.endswith(f"/evidence/{self.text.pk}/preview/"))
        frame = page.frame_locator("#uas-preview iframe")
        frame.locator("body").wait_for(timeout=5000)
        self.assertIn("سطر عربي للمعاينة", frame.locator("body").inner_text())

    def test_escape_and_close_button_close_clear_and_restore_focus(self):
        page = self.open()
        trigger = self.button(page, self.image)
        for how in ("escape", "button"):
            with self.subTest(how=how):
                trigger.click()
                page.wait_for_selector("#uas-preview[open]", timeout=3000)
                if how == "escape":
                    page.keyboard.press("Escape")
                else:
                    page.click("#uas-preview [data-preview-close]")
                page.wait_for_function("!document.querySelector('#uas-preview[open]')", timeout=3000)
                # حدث close غير متزامن في المتصفح عند Esc: نترقّب النتيجة بدل القراءة الفورية
                page.wait_for_function("document.querySelector('#uas-preview [data-preview-body]').children.length === 0", timeout=3000)
                page.wait_for_function("document.activeElement === document.querySelector(\"[data-preview-url$='/evidence/%s/preview/']\")" % self.image.pk, timeout=3000)

    def test_the_dialog_still_works_after_a_boosted_swap_replaces_main(self):
        """ملاحظة Codex: النافذة داخل #main فيستبدلها التنقل المعزَّز؛ يجب أن تعمل مستمعاتها (التعتيم وتفريغ المحتوى عند Esc) في النافذة الجديدة."""
        page = self.open()
        trigger = self.button(page, self.image)
        trigger.click()
        page.wait_for_selector("#uas-preview[open]", timeout=3000)
        page.keyboard.press("Escape")
        page.wait_for_function("!document.querySelector('#uas-preview[open]')", timeout=3000)
        page.evaluate("window.__oldDialog = document.getElementById('uas-preview')")
        page.evaluate("htmx.ajax('GET', location.pathname, {target: '#main', select: '#main', swap: 'outerHTML'})")
        page.wait_for_function("document.getElementById('uas-preview') !== window.__oldDialog", timeout=5000)
        # النافذة الجديدة: فتح ثم إغلاق بالنقر على التعتيم
        self.button(page, self.image).click()
        page.wait_for_selector("#uas-preview[open]", timeout=3000)
        page.mouse.click(8, 8)
        page.wait_for_function("!document.querySelector('#uas-preview[open]')", timeout=3000)
        # وإغلاق Esc يفرّغ المحتوى في النافذة الجديدة
        self.button(page, self.image).click()
        page.wait_for_selector("#uas-preview[open] img", timeout=3000)
        page.keyboard.press("Escape")
        page.wait_for_function("document.querySelector('#uas-preview [data-preview-body]').children.length === 0", timeout=3000)

    def test_office_files_have_no_preview_button_but_keep_download(self):
        page = self.open()
        self.assertEqual(self.button(page, self.office).count(), 0)
        self.assertEqual(page.locator(f"a[href$='/evidence/{self.office.pk}/download/']").count(), 1)

    def test_dialog_fits_a_phone_without_horizontal_overflow(self):
        page = self.open(width=360)
        self.button(page, self.image).click()
        page.wait_for_selector("#uas-preview[open]", timeout=3000)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 360)
        box = page.locator("#uas-preview").bounding_box()
        self.assertGreaterEqual(box["x"], -0.5)
        self.assertLessEqual(box["x"] + box["width"], 360.5)
