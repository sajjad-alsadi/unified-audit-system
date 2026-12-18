"""ترقيم أصول الواجهة بمحتواها (إصلاح بعد P3): الرابط `?v=` الثابت كان يُبقي CSS/JS قديماً في المتصفح مع HTML جديد.

النتيجة الملاحَظة: صفحة الدخول داخل الصدفة بعد الخروج، وزر «المزيد» ظاهر ولا يعمل، وتمييز القائمة لا يتبع الصفحة.
"""
import hashlib
import re
import tempfile
from pathlib import Path

from django.conf import settings
from django.template import engines
from django.test import SimpleTestCase, override_settings

ROOT = Path(__file__).resolve().parents[2]


def render(source):
    return engines["django"].from_string("{% load ui %}" + source).render({})


class StaticVersionTagTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        (Path(self.tmp.name) / "js").mkdir()
        self.asset = Path(self.tmp.name) / "js" / "probe.js"

    def url(self):
        with override_settings(STATICFILES_DIRS=[self.tmp.name]):
            return render("{% static_v 'js/probe.js' %}")

    def test_url_carries_a_short_content_hash(self):
        self.asset.write_text("alert(1)", encoding="utf-8")
        self.assertRegex(self.url(), rf"^/static/js/probe\.js\?v={re.escape(settings.APP_VERSION)}-[0-9a-f]{{10}}$")

    def test_url_changes_when_the_file_content_changes(self):
        self.asset.write_text("alert(1)", encoding="utf-8")
        first = self.url()
        self.asset.write_text("alert(2)", encoding="utf-8")
        self.assertNotEqual(first, self.url())

    def test_url_is_stable_when_the_content_is_unchanged(self):
        self.asset.write_text("alert(1)", encoding="utf-8")
        self.assertEqual(self.url(), self.url())

    def test_missing_file_falls_back_to_the_plain_url(self):
        with override_settings(STATICFILES_DIRS=[self.tmp.name]):
            self.assertEqual(render("{% static_v 'js/none.js' %}"), f"/static/js/none.js?v={settings.APP_VERSION}")


class RealAssetsAreVersionedTests(SimpleTestCase):
    def test_shell_assets_carry_the_app_version_and_the_content_hash(self):
        html = render('{% include "components/_assets.html" %}')
        for path, rx in (("css/app.css", r"css/app\.css\?v=[^\"']+?-([0-9a-f]{10})"), ("css/tokens.css", r"css/tokens\.css\?v=[^\"']+?-([0-9a-f]{10})"),
                         ("js/app.js", r"js/app\.js\?v=[^\"']+?-([0-9a-f]{10})"), ("vendor/htmx.min.js", r"htmx\.min\.js\?v=[^\"']+?-([0-9a-f]{10})")):
            with self.subTest(asset=path):
                m = re.search(rx, html)
                self.assertTrue(m, f"{path} بلا ترقيم بالمحتوى")
                self.assertEqual(m.group(1), hashlib.sha1((ROOT / "static" / path).read_bytes()).hexdigest()[:10])
                self.assertIn(f"?v={settings.APP_VERSION}-", html)
