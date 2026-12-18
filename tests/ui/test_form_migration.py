"""ترحيل النماذج إلى `layouts/form.html` (P4-ج1، tasks/plan-ui-page-migration.md §2).

الهيكل يملك وسم `<form method=post>` وcsrf وتنبيه أخطاء النموذج وشريط الإجراءات اللاصق؛ القالب يملأ الفتحات فقط.
**سمات النموذج تُحفظ حرفياً** (حارس البيانات غير المحفوظة وعدّاد الأحرف): من كان بلا حارس يبقى بلا حارس؛ تغيير السلوك قرار مستقل لا يدخل ترحيل هيكل.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2] / "templates"
DEFAULT_ATTRS = "data-dirty-guard"  # القيمة الافتراضية للفتحة في layouts/form.html

# القالب ← السمات الفعلية على <form> قبل الترحيل (ما عدا method=post)
FORMS = {
    "accounts/admin_user_create.html": set(),
    "findings/finding_form.html": {"data-dirty-guard", "data-char-count"},
    "findings/recommendation_form.html": {"data-char-count"},
    "periodic_review/review_form.html": set(),
    "planning/item_form.html": {"data-dirty-guard"},
    "planning/plan_form.html": {"data-dirty-guard"},
    "responses/response_form.html": {"data-dirty-guard", "data-char-count"},
    "tasks/task_form.html": {"data-dirty-guard"},
    "universe/assessment_form.html": set(),
    "universe/entity_form.html": set(),
    "workpapers/workpaper_form.html": set(),
}


class FormMigrationTests(SimpleTestCase):
    def text(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_every_form_extends_the_form_archetype(self):
        for rel in FORMS:
            with self.subTest(template=rel):
                self.assertRegex(self.text(rel), r'\{%\s*extends\s+"layouts/form\.html"\s*%\}')

    def test_archetype_owns_the_form_tag_csrf_title_and_error_alert(self):
        for rel in FORMS:
            with self.subTest(template=rel):
                text = self.text(rel)
                self.assertIn("{% block page_title %}", text)
                self.assertIn("{% block form_body %}", text)
                self.assertIn("{% block form_actions %}", text)
                for forbidden in ("<form", "{% csrf_token %}", "<h1", "components/page_header.html", "alert alert-error"):
                    self.assertNotIn(forbidden, text, forbidden)

    def test_nothing_is_rendered_outside_a_block(self):
        for rel in FORMS:
            with self.subTest(template=rel):
                stripped = re.sub(r"\{%\s*block\s+(\w+)\s*%\}.*?\{%\s*endblock(?:\s+\w+)?\s*%\}", "", self.text(rel), flags=re.S)
                stripped = re.sub(r"\{%\s*(extends|load)\b[^%]*%\}|\{#.*?#\}", "", stripped, flags=re.S)
                self.assertEqual(stripped.strip(), "", f"محتوى خارج الفتحات: {stripped.strip()[:80]}")

    def test_form_attributes_are_preserved_exactly(self):
        for rel, expected in FORMS.items():
            with self.subTest(template=rel):
                m = re.search(r"\{%\s*block form_attrs\s*%\}(.*?)\{%\s*endblock(?:\s+\w+)?\s*%\}", self.text(rel), re.S)
                effective = set(m.group(1).split()) if m else set(DEFAULT_ATTRS.split())
                self.assertEqual(effective, expected, f"سمات <form> تغيّرت: {sorted(effective)} ≠ {sorted(expected)}")
