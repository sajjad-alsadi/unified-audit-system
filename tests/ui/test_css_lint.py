"""حارس CSS ساكن (بلا متصفح): تمركز العناصر العائمة بإزاحة 50% مع translateX ينكسر في RTL.

`inset-inline-start:50%` يقيس من اليمين في RTL بينما `translateX(-50%)` يتحرك دائماً نحو اليسار،
فيخرج العنصر عن الشاشة (خطأ التوست وتنبيه الخمول، tasks/plan-ui-reimagine.md §1.2 J-A). النمط الآمن:
`inset-inline:1rem; margin-inline:auto; width:max-content` (كما في `.uas-toolbar`).
"""
import re

from django.test import SimpleTestCase

from tests.test_design_system import APP_CSS, TOKENS

CENTER_OFFSET = re.compile(r"(?:^|[;{\s])(?:left|right|inset-inline-start|inset-inline-end)\s*:\s*50%")
TRANSLATE_X = re.compile(r"translateX\(\s*-?50%\s*\)|translate\(\s*-?50%")


def unsafe_centering_rules(css):
    """القواعد التي تجمع إزاحة 50% بخصائص أفقية مع translateX (تمركز غير آمن في RTL)."""
    hits = []
    for block in css.split("}"):
        if "{" not in block:
            continue
        selector, body = block.split("{", 1)
        if CENTER_OFFSET.search(";" + body) and TRANSLATE_X.search(body):
            hits.append(selector.strip().splitlines()[-1].strip())
    return hits


class RtlCenteringLintTests(SimpleTestCase):
    def test_detects_unsafe_pattern(self):
        bad = ".t{position:fixed;inset-inline-start:50%;transform:translateX(-50%)}"
        self.assertEqual(unsafe_centering_rules(bad), [".t"])
        self.assertEqual(unsafe_centering_rules(".t{position:fixed;left:50%;transform:translate(-50%,-50%)}"), [".t"])

    def test_allows_safe_pattern(self):
        good = ".t{position:fixed;inset-inline:1rem;margin-inline:auto;width:max-content}"
        self.assertEqual(unsafe_centering_rules(good), [])
        self.assertEqual(unsafe_centering_rules(".a{transform:translateX(-50%)}"), [])  # بلا إزاحة 50%

    def test_app_css_has_no_unsafe_centering(self):
        for css in (APP_CSS, TOKENS):
            self.assertEqual(unsafe_centering_rules(css.read_text(encoding="utf-8")), [], f"{css.name}: تمركز غير آمن في RTL")
