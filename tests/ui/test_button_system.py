"""حاجز نظام الأزرار (P1-أ، tasks/plan-ui-foundation.md): أربع درجات صريحة، والافتراضي محايد، بلا قواعد سياقية.

`.btn` بلا variant كان رئيسياً بالإهمال ويُقلَب سياقياً بـCSS داخل بعض الحاويات؛ فصار كل زر يصرّح بدرجته،
وما لم يصرّح يظهر محايداً (لا رئيسياً) فلا يصير أي زر «رئيسياً» بالنسيان.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

from tests.ui import lint

ROOT = Path(__file__).resolve().parents[2]
CSS = (ROOT / "static/css/app.css").read_text(encoding="utf-8")
JS = (ROOT / "static/js/app.js").read_text(encoding="utf-8")


class ButtonLintRuleTests(SimpleTestCase):
    def test_invalid_variant_is_reported(self):
        self.assertEqual(lint.button_invalid_variant('<a class="btn" data-variant="secondary">x</a>'), [1])
        self.assertEqual(lint.button_invalid_variant('<button class="btn" data-variant="link">x</button>'), [1])

    def test_the_four_degrees_are_accepted(self):
        for v in ("primary", "outline", "ghost", "destructive"):
            self.assertEqual(lint.button_invalid_variant(f'<a class="btn" data-variant="{v}">x</a>'), [], v)

    def test_dynamic_or_missing_variants_are_not_this_rules_business(self):
        self.assertEqual(lint.button_invalid_variant('<a class="btn" data-variant="{{ v }}">x</a>'), [])
        self.assertEqual(lint.button_invalid_variant('<a class="btn">x</a>'), [])
        self.assertEqual(lint.button_invalid_variant('<a class="other" data-variant="secondary">x</a>'), [])


class ButtonCssTests(SimpleTestCase):
    def test_a_button_without_variant_is_neutral_not_primary(self):
        self.assertRegex(CSS, r"(?m)^\.btn:not\(\[data-variant\]\)[^{]*\{[^}]*background:var\(--color-surface\)")

    def test_no_context_dependent_button_look(self):
        offenders = re.findall(r"\.uas-(?:actions|tabs|filters)[^{,]*\.btn[^{,]*:not\(\[data-variant\]\)", CSS)
        self.assertEqual(offenders, [], "مظهر الزر لا يتبع الحاوية؛ صرّح بـdata-variant")


class ButtonScriptTests(SimpleTestCase):
    def test_buttons_created_by_script_declare_their_variant(self):
        for m in re.finditer(r'class="btn"|className = "btn"', JS):
            self.assertIn("data-variant", JS[m.start(): m.start() + 220], JS[max(0, m.start() - 40): m.start() + 80])
