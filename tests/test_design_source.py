"""design-system/ هو الوثيقة الحاكمة للتصميم: هذا الحارس يمنع انحرافه عن الكود."""
import re
from urllib.parse import unquote

from django.test import SimpleTestCase

from tests.test_design_system import ROOT, defined_classes, used_classes

SYSTEM = ROOT / "design-system"
COMPONENTS = SYSTEM / "components"
PREVIEWS = sorted(COMPONENTS.glob("*/preview.html"))
DOCS = [SYSTEM / "README.md", SYSTEM / "icons.md", *sorted(COMPONENTS.glob("*/README.md")), ROOT / "DESIGN.md", ROOT / "AGENTS.md",
        ROOT / "CLAUDE.md", ROOT / "docs/README.md", ROOT / "docs/design-system.md", ROOT / "docs/specs/periodic-review-advances.md"]


class DesignSourceTests(SimpleTestCase):
    def test_every_component_is_complete_and_indexed(self):
        index = (SYSTEM / "README.md").read_text(encoding="utf-8")
        folders = {p.name for p in COMPONENTS.iterdir() if p.is_dir()}
        self.assertEqual(folders, set(re.findall(r"\]\(components/(\w+)/README\.md\)", index)))
        for name in folders:
            for part in ("README.md", "preview.html"):
                self.assertTrue((COMPONENTS / name / part).is_file(), f"{name}/{part} مفقود")

    def test_every_shared_template_is_documented(self):
        docs = "\n".join(p.read_text(encoding="utf-8") for p in DOCS if SYSTEM in p.parents)
        missing = [p.name for p in sorted((ROOT / "templates/components").glob("[!_]*.html")) if f"components/{p.name}" not in docs]
        self.assertEqual(missing, [], "قالب مشترك بلا مكوّن في design-system/components")

    def test_previews_use_the_application_styles_only(self):
        defined = defined_classes()
        for path in PREVIEWS:
            text = path.read_text(encoding="utf-8")
            own = set(re.findall(r"\.([a-z][\w-]*)", " ".join(re.findall(r"<style>(.*?)</style>", text, re.S))))
            with self.subTest(path.parent.name):
                self.assertEqual(used_classes(text) - defined - own, set())
                self.assertNotRegex(text, r"""(?:src|href)=["']https?://""")
                for ref in re.findall(r"""(?:src|href)="(\.\./[^"#]+)""", text):
                    self.assertTrue((path.parent / ref).resolve().exists(), ref)

    def test_links_and_named_files_exist(self):
        for doc in DOCS:
            text = doc.read_text(encoding="utf-8")
            for ref in re.findall(r"\]\((?!https?:|#)([^)#\s]+)", text):
                self.assertTrue((doc.parent / unquote(ref)).exists(), f"{doc.relative_to(ROOT)} يشير إلى مفقود: {ref}")

    def test_every_screen_is_referenced(self):
        docs = "\n".join(p.read_text(encoding="utf-8") for p in DOCS)
        self.assertEqual([p.name for p in (SYSTEM / "screens").glob("*.png") if f"screens/{p.name}" not in docs], [])

    def test_tokens_named_in_the_system_exist(self):
        css = (ROOT / "static/css/tokens.css").read_text(encoding="utf-8")
        named = set(re.findall(r"`-{0,2}((?:color|space|radius|shadow|motion|ease|border|risk|touch)-[a-z0-9-]*[a-z0-9])`", (SYSTEM / "README.md").read_text(encoding="utf-8")))
        self.assertTrue(named)
        self.assertEqual([n for n in sorted(named) if f"--{n}:" not in css], [])
