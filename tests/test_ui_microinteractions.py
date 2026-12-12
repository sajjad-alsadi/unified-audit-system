"""اختبارات التفاعلات الدقيقة — دفعة 1: السمة ثلاثية الحالة والانتقال والحالة الفارغة.

المرجع: tasks/plan-microinteractions.md وdesign-system/unified-audit-system/MASTER.md.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


class ThemeTriStateTests(SimpleTestCase):
    """01 السمة: فاتح/داكن/تلقائي صريح مع انتقال ألوان 200ms محترم reduced-motion."""

    def test_prepaint_script_distinguishes_explicit_light(self):
        for name in ("templates/base.html", "templates/base_auth.html"):
            src = read(name)
            self.assertIn('t!=="light"', src, f"سكربت ما قبل الرسم في {name} لا يفصل الخيار الفاتح الصريح عن التلقائي")

    def test_toggle_button_declares_three_state_labels(self):
        src = read("templates/base.html")
        for attr in ("data-label-light", "data-label-dark", "data-label-auto"):
            self.assertIn(attr, src, f"زر تبديل السمة يفتقد {attr}")

    def test_auto_state_icon_present_in_sprite(self):
        self.assertIn('id="i-monitor"', read("templates/components/_icons.html"))

    def test_theme_anim_rule_uses_motion_tokens_and_respects_reduced_motion(self):
        css = read("static/css/app.css")
        self.assertIn("uas-theme-anim", css)
        self.assertIn("var(--motion-base)", css)
        rule_start = css.find("uas-theme-anim")
        gate = css.rfind("@media(prefers-reduced-motion:no-preference)", 0, rule_start)
        self.assertGreaterEqual(gate, 0, "انتقال السمة غير محوَّط بـprefers-reduced-motion")

    def test_pdf_templates_stay_light(self):
        pdf_dir = ROOT / "templates_pdf"
        for path in pdf_dir.rglob("*.html"):
            src = path.read_text(encoding="utf-8")
            self.assertNotIn("data-theme", src, f"{path.name} يشير إلى سمة داكنة")
            self.assertNotIn("uas-theme", src, f"{path.name} يقرأ تفضيل السمة")


class EmptyStateTransitionTests(SimpleTestCase):
    """11 انتقال الحالة الفارغة وتمييزها عن «لا نتائج للفلترة»."""

    def test_empty_state_component_supports_filtered_variant(self):
        src = read("templates/components/empty_state.html")
        self.assertIn('variant == "filtered"', src)
        self.assertIn("clear_url", src)
        self.assertIn("مسح الفلاتر", src)

    def test_empty_state_entrance_motion_gated_by_reduced_motion(self):
        css = read("static/css/app.css")
        self.assertIn("uas-empty-in", css)
        rule_start = css.find("uas-empty-in")
        gate = css.rfind("@media(prefers-reduced-motion:no-preference)", 0, rule_start)
        self.assertGreaterEqual(gate, 0, "حركة دخول الحالة الفارغة غير محوَّطة بـprefers-reduced-motion")

    def test_followup_empty_state_uses_filtered_variant_with_clear_link(self):
        src = read("templates/findings/followup_list.html")
        self.assertIn('variant="filtered"', src)
        self.assertIn("clear_url", src)
