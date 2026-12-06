"""حارس نظام الأيقونات (sprite Lucide في components/_icons.html).

يفشل عند: مرجع `#i-*` بلا رمز مقابل في الـsprite، تكرار معرّف رمز، استهلاك مباشر
عبر `<use href="#i-...">` خارج مكوّن `components/icon.html`، أو مراجع مُصيَّرة
في اللوحة الرئيسية بلا رموز معرَّفة.
"""
import re
from pathlib import Path

from django.test import TestCase
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles

from tests.base import BaseUserTestCase
from tests.base import make_user
from tests.test_periodic_review import _login

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "templates"
SPRITE = TEMPLATES / "components" / "_icons.html"

SYMBOL_RE = re.compile(r'<symbol id="i-([a-z0-9-]+)"')
REF_RE = re.compile(r"#i-([a-z0-9-]+)")
DIRECT_USE_RE = re.compile(r'<use href="#i-')


def sprite_text():
    return SPRITE.read_text(encoding="utf-8")


def template_refs():
    refs = set()
    for path in sorted(TEMPLATES.rglob("*.html")):
        if path == SPRITE:
            continue
        refs |= set(REF_RE.findall(path.read_text(encoding="utf-8")))
    return refs


class SpriteIntegrityTest(TestCase):
    def test_symbols_are_unique_and_complete(self):
        ids = SYMBOL_RE.findall(sprite_text())
        self.assertGreaterEqual(len(ids), 16)
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_template_reference_is_defined(self):
        missing = template_refs() - set(SYMBOL_RE.findall(sprite_text()))
        self.assertEqual(missing, set())

    def test_icons_are_consumed_only_via_component(self):
        offenders = []
        for path in sorted(TEMPLATES.rglob("*.html")):
            if path.name == "_icons.html" or path.name == "icon.html":
                continue
            if DIRECT_USE_RE.search(path.read_text(encoding="utf-8")):
                offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [])


class IconsRenderTest(BaseUserTestCase):
    def test_dashboard_renders_defined_icons(self):
        SeedRoles().handle()
        auditor = make_user("icons_auditor", "auditor")
        _login(self.client, auditor.username)
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        used = set(REF_RE.findall(response.content.decode("utf-8")))
        self.assertTrue(used)
        self.assertLessEqual(used, set(SYMBOL_RE.findall(sprite_text())))
