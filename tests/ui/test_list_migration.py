"""ترحيل القوائم إلى `layouts/list.html` (P4-ب1، tasks/plan-ui-page-migration.md §2).

كل قائمة تملأ فتحات الهيكل (`page_title`/`page_crumb`/`page_subtitle`/`page_actions`/`toolbar`/`results`) فيملك الهيكل الرأس والإيقاع،
ولا يبقى `<h1>` خام ولا include لرأس الصفحة داخل القالب. إجراءات الرأس (إنشاء/تصدير) في `page_actions` لا في صف مستقل.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2] / "templates"

SIMPLE_LISTS = (
    "engagements/engagement_list.html",
    "planning/plan_list.html",
    "findings/followup_list.html",
    "periodic_review/review_list.html",
    "tasks/my_list.html",
    "universe/entity_list.html",
    "sampling/run_list.html",
    "txn_analysis/batch_list.html",
    "reports/report_list.html",
    "responses/my_findings.html",
    "retention/records.html",
    "rcm/failure_report.html",
)


class ListMigrationTests(SimpleTestCase):
    def text(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_every_simple_list_extends_the_list_archetype(self):
        for rel in SIMPLE_LISTS:
            with self.subTest(template=rel):
                self.assertRegex(self.text(rel), r'\{%\s*extends\s+"layouts/list\.html"\s*%\}')

    def test_title_comes_from_the_archetype_slot_not_a_raw_h1_or_header_include(self):
        for rel in SIMPLE_LISTS:
            with self.subTest(template=rel):
                text = self.text(rel)
                self.assertIn("{% block page_title %}", text)
                self.assertNotIn("<h1", text)
                self.assertNotIn("components/page_header.html", text)

    def test_nothing_is_rendered_outside_a_block(self):
        """القالب الابن لا يرسم إلا داخل فتحات (غير ذلك يُتجاهل بصمت)."""
        for rel in SIMPLE_LISTS:
            with self.subTest(template=rel):
                text = self.text(rel)
                self.assertNotIn("{% block content %}", text)
                stripped = re.sub(r"\{%\s*block\s+(\w+)\s*%\}.*?\{%\s*endblock[^%]*%\}", "", text, flags=re.S)
                stripped = re.sub(r"\{%\s*(extends|load)\b[^%]*%\}|\{#.*?#\}", "", stripped, flags=re.S)
                self.assertEqual(stripped.strip(), "", f"محتوى خارج الفتحات: {stripped.strip()[:80]}")
