"""جهاز اختبارات المتصفح: خادم Django حي + Chromium عبر Playwright (حاجزا G4/G5).

Playwright أداة تطوير فقط (`requirements-dev.in`). محلياً: غيابه أو غياب Chromium يتخطى الاختبارات برسالة صريحة؛
وفي وظيفة CI المخصصة (`UI_BROWSER_REQUIRED=1`) يُفشلها فلا يمر شيء بصمت. (لا يُستدل بـ`CI=true` لأن وظيفة
الاختبارات العادية تعمل في CI بلا Playwright وتتخطاها عمداً.)
"""
import os
from unittest import SkipTest

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.db import connections

# Playwright المتزامن يشغّل حلقة أحداث في الخيط الرئيسي؛ Django يرفض الوصول إلى قاعدة البيانات
# من خيط فيه حلقة تعمل إلا بهذا الاستثناء (نمط معتمد لاختبارات المتصفح، ولا أثر له خارج الاختبارات).
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

REQUIRED = os.environ.get("UI_BROWSER_REQUIRED") == "1"


class BrowserTestCase(StaticLiveServerTestCase):
    # LiveServerTestCase يفرّغ القاعدة بعد كل اختبار فيمحو بيانات الترحيلات (المراجع الإلزامية، تصنيفات الأسباب…)؛
    # هذا الخيار يستعيدها لكل اختبار، وإلا يفشل أي اختبار يلي اختباراً آخر في الصنف نفسه أو غيره.
    serialized_rollback = True
    _pw = None
    _browser = None

    @classmethod
    def setUpClass(cls):
        # بعد تشغيل Playwright يصير اتصال القاعدة في خيط الاختبار كائناً آخر لا يحمل ما سلسله المشغّل من بيانات
        # الترحيلات، فلا تعمل serialized_rollback؛ نلتقطه قبل التشغيل ونُسنده إلى الاتصال الجديد بعده.
        serialized = {alias: connections[alias]._test_serialized_contents for alias in connections if hasattr(connections[alias], "_test_serialized_contents")}
        try:
            from playwright.sync_api import sync_playwright

            cls._pw = sync_playwright().start()
            cls._browser = cls._pw.chromium.launch()
        except Exception as exc:  # أي فشل تشغيل (غياب الحزمة أو المتصفح) يُعامل بسياسة التخطي/الإلزام نفسها
            if cls._pw is not None:
                cls._pw.stop()
                cls._pw = None
            if REQUIRED:
                raise
            raise SkipTest(f"اختبارات المتصفح تحتاج Playwright وChromium ({type(exc).__name__}: {exc}); إلزامية في وظيفة ui-audit") from exc
        for alias, contents in serialized.items():
            connections[alias]._test_serialized_contents = contents
            # اختبار TransactionTestCase سابق قد يفرّغ القاعدة مع post_migrate فيعيد أنواع المحتوى بمعرّفات جديدة،
            # فتتعارض مع المحتوى المسلسل عند الاستعادة؛ نبدأ من قاعدة فارغة كما يتوقع Django ثم يستعيدها هو.
            call_command("flush", verbosity=0, interactive=False, database=alias, inhibit_post_migrate=True)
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

    def new_context(self, *, width=1440, height=900, locale="ar", dark=False, cookies=None, pin_theme=True, scale=1):
        context = self._browser.new_context(
            viewport={"width": width, "height": height}, device_scale_factor=scale, locale="ar-IQ" if locale == "ar" else "en-US",
            color_scheme="dark" if dark else "light",
            # الحزمة تحقن سكربت الفحص (axe) وتقيّم تعابير نصية؛ سياسة CSP للمنتَج (م-08) تمنعهما، فتُتجاوز
            # في متصفح الاختبار وحده. السياسة نفسها مختبَرة في tests/test_review_rest_identity_csp.py.
            bypass_csp=True,
        )
        if pin_theme:  # يثبّت المظهر عند كل تحميل؛ يُعطَّل في اختبار ثبات المظهر نفسه
            context.add_init_script(f"try{{localStorage.setItem('uas-theme','{'dark' if dark else 'light'}')}}catch(e){{}}")
        if cookies:
            context.add_cookies(cookies)
        self.addCleanup(context.close)
        return context

    def new_page(self, **kwargs):
        return self.new_context(**kwargs).new_page()
