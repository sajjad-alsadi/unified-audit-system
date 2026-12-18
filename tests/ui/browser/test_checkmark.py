"""علامة ✓ في قائمة شروط كلمة المرور لا تنعكس في RTL: شكلها (ذراع قصير يسار وطويل يمين) لا يتبع اتجاه النص."""
from pathlib import Path

from tests.ui.browser.harness import BrowserTestCase

ROOT = Path(__file__).resolve().parents[3]
CSS = (ROOT / "static/css/tokens.css").read_text(encoding="utf-8") + (ROOT / "static/css/app.css").read_text(encoding="utf-8")


class PasswordChecklistMarkTests(BrowserTestCase):
    def sides(self, direction):
        pg = self.new_page(width=600, height=300)
        pg.set_content(f"<!doctype html><html dir='{direction}' lang='{'ar' if direction == 'rtl' else 'en'}'><body><ul class='uas-pw-checklist'><li class='is-ok'>x</li></ul></body></html>")
        pg.add_style_tag(content=CSS)
        return pg.evaluate("""() => {
            const cs = getComputedStyle(document.querySelector('li'), '::before');
            return {left: cs.borderLeftWidth, right: cs.borderRightWidth, bottom: cs.borderBottomWidth, top: cs.borderTopWidth, transform: cs.transform};
        }""")

    def test_check_mark_shape_is_identical_in_rtl_and_ltr(self):
        rtl, ltr = self.sides("rtl"), self.sides("ltr")
        self.assertEqual(rtl, ltr, "شكل علامة ✓ يختلف بين RTL وLTR (تنعكس)")

    def test_check_mark_has_a_left_and_a_bottom_arm_only(self):
        for direction in ("rtl", "ltr"):
            with self.subTest(direction=direction):
                s = self.sides(direction)
                self.assertEqual((s["left"], s["bottom"]), ("2px", "2px"))
                self.assertEqual((s["right"], s["top"]), ("0px", "0px"))
