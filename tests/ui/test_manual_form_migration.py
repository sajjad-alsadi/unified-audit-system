"""ترحيل النماذج المكتوبة يدوياً إلى `layouts/form.html` (P4-ج2، tasks/plan-ui-page-migration.md §2).

أربعة قوالب حقولها مكتوبة بيد الصفحة (لا حلقة `form`): إنشاء تقرير، تنفيذ عينة، استيراد معاملات، الرأي المهني السنوي.
اثنان منها يرفعان ملفات، فسمات `<form>` الأمنية (`enctype` و`action`) وسمات حقل الملف (`accept` و`required`) تُحفظ حرفياً:
ضياع `enctype` يُسقط الملف بصمت، وضياع `accept`/`required` يوسّع ما يقبله الحقل في المتصفح (الخادم يبقى الضابط).
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2] / "templates"

FORMS = {
    "reports/report_form.html": [],
    "sampling/run_form.html": ['enctype="multipart/form-data"', "action=\"{% url 'sampling:run_create' engagement.pk %}\""],
    "txn_analysis/import_form.html": ['enctype="multipart/form-data"', "action=\"{% url 'txn_analysis:import_create' %}\""],
    "reports/annual_opinion_form.html": [],
}
FILE_INPUTS = {
    "sampling/run_form.html": '<input type="file" name="community_file" id="id_community_file" accept=".csv,.xlsx" required>',
    "txn_analysis/import_form.html": '<input type="file" name="txn_file" id="id_txn_file" accept=".csv,.xlsx" required>',
}


class ManualFormMigrationTests(SimpleTestCase):
    def text(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_every_form_extends_the_form_archetype(self):
        for rel in FORMS:
            with self.subTest(template=rel):
                self.assertRegex(self.text(rel), r'\{%\s*extends\s+"layouts/form\.html"\s*%\}')

    def test_archetype_owns_the_form_tag_csrf_and_title(self):
        for rel in FORMS:
            with self.subTest(template=rel):
                text = self.text(rel)
                self.assertIn("{% block page_title %}", text)
                self.assertIn("{% block form_body %}", text)
                self.assertIn("{% block form_actions %}", text)
                for forbidden in ("<form", "{% csrf_token %}", "<h1", "components/page_header.html"):
                    self.assertNotIn(forbidden, text, forbidden)

    def test_nothing_is_rendered_outside_a_block(self):
        for rel in FORMS:
            with self.subTest(template=rel):
                stripped = re.sub(r"\{%\s*block\s+(\w+)\s*%\}.*?\{%\s*endblock(?:\s+\w+)?\s*%\}", "", self.text(rel), flags=re.S)
                stripped = re.sub(r"\{%\s*(extends|load)\b[^%]*%\}|\{#.*?#\}", "", stripped, flags=re.S)
                self.assertEqual(stripped.strip(), "", f"محتوى خارج الفتحات: {stripped.strip()[:80]}")

    def test_form_attributes_are_preserved_exactly(self):
        """السمات الفعلية على <form> = ما في فتحة form_attrs فقط (لا حارس افتراضي: لم يكن لهذه النماذج حارس)."""
        for rel, required in FORMS.items():
            with self.subTest(template=rel):
                m = re.search(r"\{%\s*block form_attrs\s*%\}(.*?)\{%\s*endblock(?:\s+\w+)?\s*%\}", self.text(rel), re.S)
                self.assertIsNotNone(m, "يجب تعريف form_attrs صراحةً كي لا يُضاف الحارس الافتراضي")
                attrs = m.group(1)
                self.assertNotIn("data-dirty-guard", attrs)
                for needle in required:
                    self.assertIn(needle, attrs)
                if not required:
                    self.assertEqual(attrs.strip(), "")

    def test_upload_inputs_keep_accept_and_required_verbatim(self):
        for rel, tag in FILE_INPUTS.items():
            with self.subTest(template=rel):
                self.assertIn(tag, self.text(rel))
