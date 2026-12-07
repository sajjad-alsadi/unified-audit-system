"""يجمع كل قوالب النظام لكشف أخطاء البناء (TemplateSyntaxError) قبل الطلب."""

from pathlib import Path

from django.template.loader import get_template
from django.test import TestCase

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


class TemplateSyntaxTests(TestCase):
    def test_all_templates_compile(self):
        paths = sorted(
            p.relative_to(TEMPLATES_DIR).as_posix()
            for p in TEMPLATES_DIR.rglob("*.html")
        )
        self.assertGreater(len(paths), 70)
        broken = []
        for name in paths:
            try:
                get_template(name)
            except Exception as exc:
                broken.append(f"{name}: {exc}")
        self.assertEqual(broken, [])
