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


# P4-ب2: قوائم فيها نماذج POST داخل الصفوف أو بطاقات إنشاء؛ تُرحَّل بالهيكل نفسه دون أي تغيير في النماذج وبواباتها
ROW_FORM_LISTS = (
    "notifications/notification_list.html",
    "txn_analysis/rule_list.html",
    "rcm/template_list.html",
    "reports/text_list.html",
    "retention/requests.html",
    "retention/register.html",
)
ALL_LISTS = SIMPLE_LISTS + ROW_FORM_LISTS


class ListMigrationTests(SimpleTestCase):
    def text(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_every_simple_list_extends_the_list_archetype(self):
        for rel in ALL_LISTS:
            with self.subTest(template=rel):
                self.assertRegex(self.text(rel), r'\{%\s*extends\s+"layouts/list\.html"\s*%\}')

    def test_title_comes_from_the_archetype_slot_not_a_raw_h1_or_header_include(self):
        for rel in ALL_LISTS:
            with self.subTest(template=rel):
                text = self.text(rel)
                self.assertIn("{% block page_title %}", text)
                self.assertNotIn("<h1", text)
                self.assertNotIn("components/page_header.html", text)

    def test_nothing_is_rendered_outside_a_block(self):
        """القالب الابن لا يرسم إلا داخل فتحات (غير ذلك يُتجاهل بصمت)."""
        for rel in ALL_LISTS:
            with self.subTest(template=rel):
                text = self.text(rel)
                self.assertNotIn("{% block content %}", text)
                stripped = re.sub(r"\{%\s*block\s+(\w+)\s*%\}.*?\{%\s*endblock(?:\s+\w+)?\s*%\}", "", text, flags=re.S)
                stripped = re.sub(r"\{%\s*(extends|load)\b[^%]*%\}|\{#.*?#\}", "", stripped, flags=re.S)
                self.assertEqual(stripped.strip(), "", f"محتوى خارج الفتحات: {stripped.strip()[:80]}")

    def test_row_form_lists_keep_every_post_form_and_its_gate(self):
        """الترحيل لا يمسّ النماذج: كل action وكل بوابة صلاحية في القالب بقيت (تُقارَن بما في الرأس السابق للفرع)."""
        expected = {
            "notifications/notification_list.html": ["notifications:read_all", "notifications:read"],
            "txn_analysis/rule_list.html": ["txn_analysis:rule_create", "txn_analysis:rule_approve", "txn_analysis:rule_disable"],
            "rcm/template_list.html": ["rcm:template_create", "'rcm.author'"],
            "reports/text_list.html": ["reports:text_create"],
            "retention/requests.html": ["retention:request_approve", "retention:request_reject", "retention:request_execute", "'retention.approve_destruction'"],
            "retention/register.html": ["retention:request_create"],
        }
        for rel, needles in expected.items():
            with self.subTest(template=rel):
                text = self.text(rel)
                for needle in needles:
                    self.assertIn(needle, text)
                self.assertEqual(text.count("{% csrf_token %}"), text.count("<form method=\"post\""), "نموذج POST بلا csrf")
