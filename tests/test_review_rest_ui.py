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
