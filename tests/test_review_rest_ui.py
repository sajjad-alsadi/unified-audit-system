"""
اختبارات إصلاحات مراجعة الواجهة وإمكانية الوصول (الجولة الثانية: و-01 إلى و-15، ج-04 إلى ج-09).

كل اختبار يثبت سلوكاً كان معيباً قبل الإصلاح: رسم المكوّنات بقيم حدّية، وصيغ العرض المحلية،
وقواعد CSS/JS المشتركة. السلوك الديناميكي في app.js مُختبَر بلا متصفح عبر tests/js/review_rest_ui.test.js.
"""
from pathlib import Path

from django.template.loader import render_to_string
from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parent.parent


def render_component(name, **context):
    return render_to_string(f"components/{name}.html", context)


class KpiCardZeroValueTest(SimpleTestCase):
    """و-02: قيمة المؤشر صفر تُعرض (كانت {% if value %} تخفيها)."""

    def test_zero_value_is_rendered(self):
        html = render_component("kpi_card", label="حرجة", value=0)
        self.assertIn('<div class="uas-kpi__value">0</div>', html)

    def test_zero_percent_renders_empty_bar(self):
        html = render_component("kpi_card", label="الخطة", value="0/4", percent=0)
        self.assertIn('<progress class="uas-kpi__bar" max="100" value="0"', html)

    def test_missing_value_still_hidden(self):
        self.assertNotIn("uas-kpi__value", render_component("kpi_card", label="حرجة"))
        self.assertNotIn("uas-kpi__value", render_component("kpi_card", label="حرجة", value=None))
        self.assertNotIn("uas-kpi__value", render_component("kpi_card", label="حرجة", value=""))
        self.assertNotIn("uas-kpi__bar", render_component("kpi_card", label="حرجة", value=3))


class LocaleDisplayFormatsTest(SimpleTestCase):
    """و-04 وو-05: العرض الافتراضي للتواريخ yyyy/mm/dd والفاصلة العشرية «.» في اللغتين (PRD F5).

    القوالب التي تطبع {{ obj.date_field }} بلا مرشّح (سجلات الإتلاف والصحة) ترث صيغة اللغة، فالضابط هنا في ملفات الصيغ.
    """

    def render(self, value, lang):
        from django.template import Context, Template
        from django.utils import translation

        with translation.override(lang):
            return Template("{{ v }}").render(Context({"v": value}))

    def test_dates_render_yyyy_mm_dd_in_both_languages(self):
        from datetime import date, datetime

        for lang in ("ar", "en"):
            self.assertEqual(self.render(date(2026, 3, 7), lang), "2026/03/07", lang)
            self.assertEqual(self.render(datetime(2026, 3, 7, 9, 5), lang), "2026/03/07 09:05", lang)

    def test_short_formats_follow_the_same_rule(self):
        from datetime import date, datetime

        from django.utils import formats, translation

        for lang in ("ar", "en"):
            with translation.override(lang):
                self.assertEqual(formats.date_format(date(2026, 3, 7), "SHORT_DATE_FORMAT"), "2026/03/07", lang)
                self.assertEqual(formats.date_format(datetime(2026, 3, 7, 9, 5), "SHORT_DATETIME_FORMAT"),
                                 "2026/03/07 09:05", lang)

    def test_decimal_separator_is_a_dot_in_arabic(self):
        from decimal import Decimal

        self.assertEqual(self.render(Decimal("1234.5"), "ar"), "1234.5")
        self.assertEqual(self.render(1234.5, "ar"), "1234.5")
        self.assertEqual(self.render(Decimal("1234.5"), "en"), "1234.5")


def run_js_scenario(test, scenario):
    """يشغّل سيناريو واحداً من tests/js/review_rest_ui.test.js (حزام Node بلا اعتماديات)؛ يُتخطّى بلا node."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        test.skipTest("node غير متوفر في هذه البيئة")
    result = subprocess.run(
        [node, str(ROOT / "tests" / "js" / "review_rest_ui.test.js"), scenario],
        capture_output=True, text=True, timeout=120,
    )
    test.assertEqual(result.returncode, 0, f"فشل سيناريو {scenario}:\n{result.stdout}\n{result.stderr}")
    test.assertIn("failed: 0", result.stdout)


class DeadlineCountdownLocaleTest(SimpleTestCase):
    """و-06: العد التنازلي يربط اليوم والساعة بقالب مترجم وصيغ جمع اللغة، لا «و» العربية الثابتة."""

    def test_js_countdown_scenarios(self):
        run_js_scenario(self, "w06")

    def test_base_carries_the_translated_pair_template(self):
        from django.utils import translation

        source = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
        self.assertIn("data-list-pair=\"{% translate '{a} و{b}' %}\"", source)
        with translation.override("en"):
            self.assertEqual(translation.gettext("{a} و{b}"), "{a} and {b}")
        self.assertNotIn('" و" + unit(', (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8"))


class EvidenceUploadMessagesTest(SimpleTestCase):
    """و-01: رفع الأدلة غير المتزامن يعرض رسائل الخادم (رفض يظهر في الصفحة، ونجاح يُعرض بعد الانتقال) بدل فقدانها."""

    def test_js_upload_scenarios(self):
        run_js_scenario(self, "w01")


class HoldConfirmAlternativeTest(SimpleTestCase):
    """و-03: الضغط المطوّل له بديل لقارئ الشاشة والتحكم الصوتي عبر #uas-confirm، دون إلغاء الضغط المطوّل للمؤشر (WCAG 2.1.1)."""

    def test_js_hold_scenarios(self):
        run_js_scenario(self, "w03")


APP_CSS = ROOT / "static" / "css" / "app.css"


class ThemeToggleIconOnPhonesTest(SimpleTestCase):
    """و-07: قاعدة إخفاء نصوص أزرار الشريط العلوي على الهاتف لا تُخفي أيقونات تبديل السمة (span.uas-theme__icon)."""

    def test_mobile_label_rule_spares_theme_icons(self):
        import re

        css = APP_CSS.read_text(encoding="utf-8")
        rules = re.findall(r"(\.uas-topbar__btn span[^{]*)\{display:none\}", css)
        self.assertTrue(rules, "قاعدة إخفاء نصوص أزرار الشريط العلوي غير موجودة")
        for selector in rules:
            self.assertIn(":not(.uas-theme__icon)", selector, selector)


TOKENS_CSS = ROOT / "static" / "css" / "tokens.css"


def _contrast(a, b):
    def lum(h):
        h = h.lstrip("#")
        rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _token(block, name):
    import re

    match = re.search(r"--" + re.escape(name) + r":\s*([^;]+);", block)
    return match.group(1).strip() if match else None


class NonTextContrastTest(SimpleTestCase):
    """و-08: إطار الحقول ومؤشر التركيز بتباين 3:1 على الأقل (WCAG 1.4.11) في الوضعين."""

    def setUp(self):
        css = TOKENS_CSS.read_text(encoding="utf-8")
        self.light, self.dark = css.split('[data-theme="dark"]{', 1)

    def resolve(self, block, value):
        while value and value.startswith("var(--"):
            value = _token(block, value[6:-1]) or _token(self.light, value[6:-1])
        return value

    def test_input_border_contrast_light(self):
        border = _token(self.light, "input")
        for surface in (_token(self.light, "color-surface"), _token(self.light, "color-bg")):
            self.assertGreaterEqual(_contrast(border, surface), 3.0, (border, surface))

    def test_input_border_contrast_dark(self):
        border = self.resolve(self.dark, _token(self.dark, "input"))
        for surface in (_token(self.dark, "dark-bg"), _token(self.dark, "dark-card")):
            self.assertGreaterEqual(_contrast(border, surface), 3.0, (border, surface))

    def test_focus_indicator_is_a_solid_primary_outline_everywhere(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(":focus-visible{outline:2px solid var(--color-primary)!important", css)
        self.assertNotIn(":focus-visible{outline:0", css)
        self.assertNotIn("outline:2px solid var(--ring)", css)
        self.assertGreaterEqual(_contrast(_token(self.light, "color-primary"), "#ffffff"), 3.0)
        dark_primary = self.resolve(self.dark, _token(self.dark, "color-primary"))
        self.assertGreaterEqual(_contrast(dark_primary, _token(self.dark, "dark-bg")), 3.0)


class ToastAccessibilityTest(SimpleTestCase):
    """و-09: التنبيه اللحظي يُعلَن عبر المنطقة الحية وله زر إغلاق مترجم، ولا ينقضي أثناء المرور أو التركيز."""

    def test_js_toast_scenarios(self):
        run_js_scenario(self, "w09")

    def test_close_label_is_translated_on_body(self):
        source = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
        self.assertIn("data-toast-close=\"{% translate 'إغلاق' %}\"", source)
        self.assertIn(".uas-toast__close{", APP_CSS.read_text(encoding="utf-8"))


class DashboardChartTableTest(SimpleTestCase):
    """و-10: بيانات مخطط لوحة المؤشرات متاحة لقارئ الشاشة في جدول مخفي بصرياً، والمخطط المرئي مستبعد من شجرة الوصول."""

    databases = "__all__"

    def test_chart_has_visually_hidden_data_table(self):
        import re

        from django.urls import reverse

        from apps.accounts.management.commands.seed_roles import Command as SeedRoles
        from tests.base import make_user
        from tests.test_role_dashboard import _login

        SeedRoles().handle()
        make_user("chief", "head")
        _login(self.client, "chief")
        html = self.client.get(reverse("core:dashboard")).content.decode()
        self.assertIn('class="uas-chart" aria-hidden="true"', html)
        table = re.search(r'<table class="sr-only">(.*?)</table>', html, re.S)
        self.assertIsNotNone(table, "لا جدول بديل للمخطط")
        body = table.group(1)
        self.assertIn("<caption>", body)
        self.assertIn('<th scope="col">', body)
        self.assertEqual(body.count('<th scope="row">'), html.count('class="uas-chart__col"'))
        self.assertGreater(html.count('class="uas-chart__col"'), 0)


class NotificationCountOobTest(SimpleTestCase):
    """و-13: عداد التنبيهات في الشريط العلوي يُحدَّث مع كل تنقل معزَّز عبر hx-select-oob (معرّف ثابت في الصفحة)."""

    def test_bell_has_id_listed_in_select_oob(self):
        import re

        source = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
        oob = re.search(r'hx-select-oob="([^"]+)"', source).group(1).split(",")
        self.assertIn("#uas-notif", oob)
        bell = re.search(r"<a [^>]*href=\"{% url 'notifications:list' %}\"[^>]*>", source).group(0)
        self.assertIn('id="uas-notif"', bell)


class PartialRequestSessionEndTest(SimpleTestCase):
    """و-14: انتهاء الجلسة أثناء تصفية جزئية لا يُدرج صفحة الدخول في منطقة النتائج بل ينتقل إليها تنقلاً كاملاً."""

    def test_js_partial_login_scenarios(self):
        run_js_scenario(self, "w14")


class ArabicKeyboardShortcutsTest(SimpleTestCase):
    """و-15: اختصارات Ctrl+K و? و/ تعمل بلوحة المفاتيح العربية عبر e.code."""

    def test_js_shortcut_scenarios(self):
        run_js_scenario(self, "w15")


class VendorInventoryTest(SimpleTestCase):
    """و-12: كل ملف مكتبة أو خط مضمّن في static/ مجرود في static/vendor/INVENTORY.md بإصداره وبصمته، مع خطة ترقية htmx."""

    INVENTORY = ROOT / "static" / "vendor" / "INVENTORY.md"

    def test_every_served_vendor_file_is_inventoried_with_its_hash(self):
        import hashlib

        text = self.INVENTORY.read_text(encoding="utf-8")
        files = [p for p in (ROOT / "static" / "vendor").rglob("*") if p.is_file() and p.suffix != ".md"]
        files += list((ROOT / "static" / "fonts").glob("*"))
        self.assertTrue(files)
        for path in files:
            rel = path.relative_to(ROOT).as_posix()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertIn(f"`{rel}`", text, f"{rel} غير مجرود")
            self.assertIn(digest, text, f"بصمة {rel} في الجرد قديمة")

    def test_htmx_version_and_upgrade_note(self):
        import re

        text = self.INVENTORY.read_text(encoding="utf-8")
        js = (ROOT / "static" / "vendor" / "htmx.min.js").read_text(encoding="utf-8")
        version = re.search(r'version:"([0-9.]+)"', js).group(1)
        self.assertIn(f"| htmx | {version} |", text)
        self.assertIn("خطة الترقية", text)


class DesignDocsReferencesTest(SimpleTestCase):
    """ج-05: مراجع الملفات في وثائق التصميم موجودة فعلاً، ولا تذكر صنفاً ميتاً لتبديل السمة."""

    def test_referenced_component_files_exist(self):
        import re

        for doc in ("DESIGN.md", "design-system/README.md", "docs/design-system.md"):
            text = (ROOT / doc).read_text(encoding="utf-8")
            refs = set(re.findall(r"`((?:static|templates)/[^`\s*{<]+)`", text))
            refs |= {"templates/" + r for r in re.findall(r"`(components/[^`\s*{<]+\.html)`", text)}
            for ref in sorted(refs):
                self.assertTrue((ROOT / ref).exists(), f"{doc} يذكر ملفاً غير موجود: {ref}")

    def test_theme_toggle_documented_where_it_lives(self):
        text = (ROOT / "docs/design-system.md").read_text(encoding="utf-8")
        self.assertNotIn("`.uas-nav__theme`", text)
        self.assertIn("`#theme-toggle` · `.uas-topbar__btn`", text)


class SingleFullLogoTest(SimpleTestCase):
    """ج-06: نسخة واحدة من الشعار الأفقي (logo-full.png الشفاف) بلا ملف مكرر متطابق البايتات."""

    def test_no_byte_identical_images_and_templates_use_canonical_logo(self):
        import hashlib

        seen = {}
        for path in sorted((ROOT / "static" / "img").iterdir()):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertNotIn(digest, seen, f"{path.name} مطابق لـ {seen.get(digest)}")
            seen[digest] = path.name
        for tpl in ("base.html", "base_auth.html"):
            source = (ROOT / "templates" / tpl).read_text(encoding="utf-8")
            self.assertNotIn("logo-full-transparent.png", source, tpl)


class PoToolsContextAndPluralTest(SimpleTestCase):
    """ج-08: po_tools يترجم msgctxt والجمع (msgid_plural/msgstr[n]) كما يقرؤها gettext، ولا يخلط سطورها بالمدخل السابق."""

    PO = '''msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\\n"
"Plural-Forms: nplurals=2; plural=(n != 1);\\n"

msgid "قبل"
msgstr "Before"

msgctxt "زر"
msgid "حفظ"
msgstr "Save"

msgctxt "اسم"
"مركّب"
msgid "حفظ"
msgstr "Saving"

msgid "ملف واحد"
msgid_plural "%(n)s ملفات"
msgstr[0] "One file"
msgstr[1] "%(n)s files"
'''

    def test_compile_round_trip(self):
        import gettext
        import importlib.util
        import tempfile

        spec = importlib.util.spec_from_file_location("po_tools", ROOT / "scripts" / "po_tools.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            po = Path(tmp) / "t.po"
            po.write_text(self.PO, encoding="utf-8")
            mo = Path(tmp) / "t.mo"
            module.write_mo(module.parse_po(po), mo)
            with mo.open("rb") as handle:
                catalog = gettext.GNUTranslations(handle)
        self.assertEqual(catalog.gettext("قبل"), "Before")
        self.assertEqual(catalog.pgettext("زر", "حفظ"), "Save")
        self.assertEqual(catalog.pgettext("اسممركّب", "حفظ"), "Saving")
        self.assertEqual(catalog.gettext("حفظ"), "حفظ", "مدخل له سياق لا يُترجم بلا سياق")
        self.assertEqual(catalog.ngettext("ملف واحد", "%(n)s ملفات", 1), "One file")
        self.assertEqual(catalog.ngettext("ملف واحد", "%(n)s ملفات", 3), "%(n)s files")
