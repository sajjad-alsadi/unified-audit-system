"""جهاز اختبارات المتصفح: خادم Django حي + Chromium عبر Playwright (حاجزا G4/G5).

Playwright أداة تطوير فقط (`requirements-dev.in`). محلياً: غيابه أو غياب Chromium يتخطى الاختبارات برسالة صريحة؛
وفي CI (متغير `UI_BROWSER_REQUIRED=1` أو `CI=true`) يُفشلها فلا يمر شيء بصمت.
"""
import os
from unittest import SkipTest

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

# Playwright المتزامن يشغّل حلقة أحداث في الخيط الرئيسي؛ Django يرفض الوصول إلى قاعدة البيانات
# من خيط فيه حلقة تعمل إلا بهذا الاستثناء (نمط معتمد لاختبارات المتصفح، ولا أثر له خارج الاختبارات).
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

REQUIRED = os.environ.get("UI_BROWSER_REQUIRED") == "1" or os.environ.get("CI") == "true"


class BrowserTestCase(StaticLiveServerTestCase):
    _pw = None
    _browser = None

    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright

            cls._pw = sync_playwright().start()
            cls._browser = cls._pw.chromium.launch()
        except Exception as exc:  # noqa: BLE001 — أي فشل تشغيل يُعامل بسياسة التخطي/الإلزام نفسها
            if cls._pw is not None:
                cls._pw.stop()
                cls._pw = None
            if REQUIRED:
                raise
            raise SkipTest(f"اختبارات المتصفح تحتاج Playwright وChromium ({type(exc).__name__}: {exc}); إلزامية في CI") from exc
        try:
            super().setUpClass()
        except Exception:
            cls._browser.close()
            cls._pw.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        if cls._browser is not None:
            cls._browser.close()
        if cls._pw is not None:
            cls._pw.stop()

    def new_context(self, *, width=1440, height=900, locale="ar", dark=False, cookies=None):
        context = self._browser.new_context(
            viewport={"width": width, "height": height}, locale="ar-IQ" if locale == "ar" else "en-US",
            color_scheme="dark" if dark else "light",
        )
        if dark:
            context.add_init_script("try{localStorage.setItem('uas-theme','dark')}catch(e){}")
        else:
            context.add_init_script("try{localStorage.setItem('uas-theme','light')}catch(e){}")
        if cookies:
            context.add_cookies(cookies)
        self.addCleanup(context.close)
        return context

    def new_page(self, **kwargs):
        return self.new_context(**kwargs).new_page()
