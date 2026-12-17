"""حاجز عرض الحقول (P1-ب): الحقل لا يمتد بعرض الصفحة. الحارس الأقوى فحص المتصفح `field_too_wide` في مصفوفة G4.

هذه الاختبارات الساكنة تثبّت الرموز والقواعد، ومنها فخّ التخصيص: سلسلة `:not()` ترفع تخصيص القاعدة العامة فتتغلب على
قواعد النوع (رقم/تاريخ)، لذا تُغلَّف بـ`:where()`.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]
CSS = (ROOT / "static/css/app.css").read_text(encoding="utf-8")
TOKENS = (ROOT / "static/css/tokens.css").read_text(encoding="utf-8")


class FieldWidthSystemTests(SimpleTestCase):
    def test_width_tokens_are_declared(self):
        for token in ("--field-w:", "--field-w-sm:", "--field-w-wide:"):
            self.assertIn(token, TOKENS)

    def test_each_control_family_has_a_max_width_rule(self):
        self.assertRegex(CSS, r"\.field select[^{]*\{max-width:var\(--field-w\)\}")
        self.assertRegex(CSS, r"\.field input\[type=date\][^{]*\{max-width:var\(--field-w-sm\)\}")
        self.assertRegex(CSS, r"\.field textarea[^{]*\{max-width:var\(--field-w-wide\)\}")

    def test_general_rule_keeps_zero_specificity_for_its_not_chain(self):
        rule = re.search(r"\.field input:where\(:not\(\[type=checkbox\]\)[^{]*\{max-width:var\(--field-w\)\}", CSS)
        self.assertIsNotNone(rule, "قاعدة العرض العامة بلا :where() فتغلب قواعد النوع (رقم/تاريخ)")

    def test_direct_controls_are_block_so_a_hint_after_a_short_field_drops_to_its_own_line(self):
        self.assertRegex(CSS, r"\.field>input:where\([^{]*\.field>select,\.field>textarea\{display:block\}")
