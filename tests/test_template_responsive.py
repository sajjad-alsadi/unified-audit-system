"""
حراس أنماط التوابّل والاستجابة (ناتج تدقيق الواجهة الشامل).

يفشل الاختبار عند:
1. استخدام as_p/as_table خارج حاوية uas-command-form.
2. خلية <td> داخل جدول uas-cards بلا data-label وليست خلية إجراءات.
3. تاريخ |date:"..." بلا عزل |bdi.
4. نص {% translate %} غير مسجَّل في كتالوج الإنجليزية.
"""
import importlib.util
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
GALLERY = "templates/core/design_gallery.html"
ACTION_TAGS = ("form", "a", "details", "button")
TD_TAG = re.compile(r"<td\b[^>]*>(.*?)</td>", re.S)
COMMENT = re.compile(r"\{#.*?#\}", re.S)
TD_OPEN = re.compile(r"<td\b[^>]*>")
TEMPLATE_TAG = re.compile(r"\{%.*?%\}", re.S)


def template_files():
    files = list((ROOT / "templates").rglob("*.html"))
    files += [p for p in (ROOT / "apps").rglob("*.html")]
    return sorted(files)


def rel(p):
    return p.relative_to(ROOT).as_posix()


def load_catalog():
    spec = importlib.util.spec_from_file_location("po_tools", ROOT / "scripts" / "po_tools.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return dict(module.parse_po(ROOT / "locale" / "en" / "LC_MESSAGES" / "django.po"))


def is_action_cell(content):
    stripped = TEMPLATE_TAG.sub("", content)
    for tag in ACTION_TAGS:
        stripped = re.sub(r"<%s\b.*?</%s>" % (tag, tag), "", stripped, flags=re.S)
    stripped = re.sub(r'<span\b[^>]*class="[^"]*hint[^"]*"[^>]*>.*?</span>', "", stripped, flags=re.S)
    stripped = re.sub(r"<[^>]+>", "", stripped)
    return not stripped.strip().strip("—–-")


def iter_cards_rows(text):
    for table in re.finditer(r"<table\b[^>]*uas-cards[^>]*>(.*?)</table>", text, re.S):
        for row in re.finditer(r"<tr\b[^>]*>(.*?)</tr>", table.group(1), re.S):
            yield row.group(1)


class FormRenderingRulesTest(SimpleTestCase):
    def test_as_p_only_inside_command_form(self):
        violations = []
        for path in template_files():
            text = COMMENT.sub("", path.read_text(encoding="utf-8"))
            for number, line in enumerate(text.splitlines(), 1):
                if re.search(r"\bas_p\b|\bas_table\b", line):
                    if "uas-command-form" not in line and rel(path) != GALLERY:
                        violations.append(f"{rel(path)}:{number}")
        self.assertEqual(violations, [])

    def test_uas_cards_cells_have_data_label(self):
        violations = []
        for path in template_files():
            text = path.read_text(encoding="utf-8")
            for row in iter_cards_rows(text):
                for match in TD_TAG.finditer(row):
                    if "data-label" not in TD_OPEN.match(match.group(0)).group(0):
                        if not is_action_cell(match.group(1)):
                            violations.append(f"{rel(path)}: {match.group(0)[:80]}")
        self.assertEqual(violations, [])

    def test_dates_are_bidi_isolated(self):
        violations = []
        pattern = re.compile(r'\{\{[^}]*\|date:"[^"]*"[^}]*\}\}')
        for path in template_files():
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for match in pattern.finditer(line):
                    if "|bdi" not in match.group(0):
                        violations.append(f"{rel(path)}:{number} {match.group(0)[:60]}")
        self.assertEqual(violations, [])

    def test_translated_strings_exist_in_english_catalog(self):
        catalog = load_catalog()
        pattern = re.compile(r"""\{\%-?\s*translate\s+"([^"]+)"\s*(?:as\s+\w+\s*)?\%""")
        violations = []
        for path in template_files():
            text = path.read_text(encoding="utf-8")
            for match in pattern.finditer(text):
                # وسم translate يضاعف «%» قبل البحث في الكتالوج (Variable.resolve)، فمفتاح الكتالوج «%%»
                if match.group(1).replace("%", "%%") not in catalog:
                    violations.append(f"{rel(path)}: {match.group(1)[:60]}")
        self.assertEqual(violations, [])
