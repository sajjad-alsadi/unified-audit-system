"""إصلاحات عرض: نِسب مخطط لوحة المؤشرات، وسهم القائمة المنسدلة، وتوسيط أرقام رمز المصادقة."""
import re
from pathlib import Path

from django.template import Context, Template

from tests.ui.browser.harness import BrowserTestCase

ROOT = Path(__file__).resolve().parents[3]
CSS = "".join(
    (ROOT / "static" / name).read_text(encoding="utf-8")
    for name in ("vendor/basecoat/basecoat.css", "css/tokens.css", "css/app.css")
)
CHART = re.search(
    r'<div class="uas-chart" aria-hidden="true">.*?{% endfor %}\s*</div>',
    (ROOT / "templates/core/dashboard.html").read_text(encoding="utf-8"),
    re.S,
).group(0)
BARS = [
    {"count": 0, "pct": 4, "label": "تموز"},
    {"count": 5, "pct": 50, "label": "آب"},
    {"count": 7, "pct": 70, "label": "أيلول"},
    {"count": 8, "pct": 80, "label": "تشرين الأول"},
    {"count": 10, "pct": 100, "label": "تشرين الثاني"},
]


class RenderCase(BrowserTestCase):
    def render(self, body, width=700, theme="light"):
        pg = self.new_page(width=width, height=500)
        pg.set_content(f"<!doctype html><html dir='rtl' lang='ar' data-theme='{theme}' class='{theme}'><body><main class='uas-main'>{body}</main></body></html>")
        pg.add_style_tag(content=CSS)
        return pg


class ChartProportionTests(RenderCase):
    def test_bars_are_proportional_and_share_one_baseline(self):
        # 280px: أسماء الأشهر المركّبة تلتف إلى سطرين فلا يجوز أن ترفع قاعدة عمودها
        for width in (280, 700):
            with self.subTest(width=width):
                pg = self.render(Template(CHART).render(Context({"chart_bars": BARS})), width)
                rows = pg.evaluate("""() => {
                    const top = document.querySelector('.uas-chart').getBoundingClientRect().top;
                    return [...document.querySelectorAll('.uas-chart__col')].map(c => {
                        const b = c.querySelector('.uas-chart__bar').getBoundingClientRect();
                        return {h: b.height, bottom: b.bottom, valueTop: c.querySelector('.uas-chart__value').getBoundingClientRect().top - top};
                    });
                }""")
                full = rows[-1]["h"]
                self.assertGreater(full, 100)
                for bar, row in zip(BARS, rows):
                    self.assertAlmostEqual(row["h"] / full * 100, bar["pct"], delta=1)
                    self.assertAlmostEqual(row["bottom"], rows[0]["bottom"], delta=1)
                    self.assertGreaterEqual(row["valueTop"], 0, "القيمة تخرج من أعلى المخطط")


class SelectArrowTests(RenderCase):
    def test_form_select_shows_one_arrow(self):
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                pg = self.render("<div class='field'><label for='s'>الحالة</label><select id='s'><option>الكل</option></select></div>", theme=theme)
                style = pg.evaluate("""() => { const c = getComputedStyle(document.querySelector('select'));
                    return {image: c.backgroundImage, repeat: c.backgroundRepeat, appearance: c.appearance}; }""")
                self.assertEqual(style["appearance"], "none")
                self.assertIn("url(", style["image"])
                self.assertEqual(style["repeat"], "no-repeat")


class OtpBoxTests(RenderCase):
    def test_digit_is_centered_in_its_box(self):
        for modifier in ("", " uas-otp--code"):
            for width in (360, 700):
                with self.subTest(modifier=modifier, width=width):
                    pg = self.render(f"<div class='field'><div class='uas-otp{modifier}' dir='ltr'><input class='uas-otp__box' type='text' maxlength='1' value='4'></div></div>", width)
                    style = pg.evaluate("""() => { const c = getComputedStyle(document.querySelector('.uas-otp__box'));
                        return [c.textAlign, c.paddingLeft, c.paddingRight, c.paddingTop, c.paddingBottom]; }""")
                    self.assertEqual(style, ["center", "0px", "0px", "0px", "0px"])
