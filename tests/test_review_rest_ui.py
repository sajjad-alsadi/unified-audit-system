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
