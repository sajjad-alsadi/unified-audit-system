"""ترحيل صفحات التفاصيل الأعلى مخاطرة (الجزء الأول) إلى `layouts/detail.html` (P4-د2-أ، tasks/plan-ui-page-migration.md §2).

الهيكل يملك الرأس وشريط الحالة والإيقاع؛ القالب يملأ الفتحات فقط. **نماذج الإجراءات وبواباتها حرفية**:
أي action أو بوابة صلاحية (`has_permission`/`can_*`/مقارنة المُعِد) تُحفظ في القالب كما كانت، فالترحيل عرض لا صلاحيات.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2] / "templates"

# القالب ← ما يجب أن يبقى فيه حرفياً (نماذج الإجراءات وبواباتها)
DETAILS = {
    "reports/report_detail.html": [
        "reports:report_submit_review", "reports:report_return_draft", "reports:report_approve", "reports:report_issue",
        "reports:report_correct", "reports:report_pdf", "reports:annual_opinion_approve", "reports:annual_opinion_write",
        "reports:report_distribute", "reports:distribution_password", "reports:distribution_download",
        # البوابة من شرط الخادم نفسه (`_offered_actions`)، ويثبت تطابقهما tests/test_report_actions.py
        "{% if can.submit %}", "{% if can.review %}", "{% if can.return_draft %}", "{% if can.approve %}", "{% if can.issue %}",
        "{% if can.correct %}", "{% if can.preview %}", "{% if can.approve_opinion %}", "{% if can.write_opinion %}",
        "{% if can.distribute %}", "{% if can.view_password %}", "{% if can.download_protected %}",
        "data-hold-confirm", "data-loading", 'hx-boost="false"', "{% csrf_token %}",
    ],
    "workpapers/workpaper_detail.html": [
        "workpapers:workpaper_submit", "workpapers:workpaper_edit", "workpapers:workpaper_archive", "workpapers:workpaper_resume",
        "workpapers:workpaper_review", "workpapers:workpaper_return", "workpapers:evidence_upload", "workpapers:evidence_download",
        "workpapers:evidence_withdraw", "can_review_workpaper", "user.id == workpaper.prepared_by_id", "user.id != workpaper.prepared_by_id",
        "data-upload-progress", 'enctype="multipart/form-data"', "data-confirm", "data-hold-confirm", "{% csrf_token %}",
    ],
    "rcm/version_detail.html": [
        "rcm:version_submit", "rcm:version_review", "rcm:version_approve", "rcm:version_new_draft", "rcm:version_edit",
        "rcm:copy_to_engagement", "'rcm.author'", "'rcm.review'", "'rcm.approve'", "data-hold-confirm", "{% csrf_token %}",
    ],
    "engagements/work_program.html": [
        "engagements:work_program_create", "engagements:work_program_approve", "engagements:procedure_edit",
        "engagements:procedure_remove", "engagements:procedure_add", "can_manage", "can_approve", "is_creator",
        "data-confirm", "{% csrf_token %}",
    ],
    "planning/plan_detail.html": [
        "planning:plan_edit", "planning:plan_internal_approve", "planning:plan_record_decision", "planning:item_create",
        "planning:item_edit", "planning:item_delete", "can_manage", "is_head", "data-confirm", "{% csrf_token %}",
    ],
    "rcm/engagement_rcm.html": [
        "rcm:link_finding", "rcm:link_work_procedure", "can_write_finding", "can_edit_work_program",
        "rcm:failure_report", "rcm:version_detail", "{% csrf_token %}",
    ],
}

BLOCK = re.compile(r"\{%\s*block\s+(\w+)\s*%\}(.*?)\{%\s*endblock(?:\s+\w+)?\s*%\}", re.S)
# متغيرات `... as name` (has_permission/translate/with) محصورة بفتحتها في Django
DEFINE = re.compile(r"\bas\s+(\w+)\s*%\}")


class DetailMigrationD2Tests(SimpleTestCase):
    def text(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_every_detail_extends_the_detail_archetype(self):
        for rel in DETAILS:
            with self.subTest(template=rel):
                self.assertRegex(self.text(rel), r'\{%\s*extends\s+"layouts/detail\.html"\s*%\}')

    def test_title_comes_from_the_archetype_slot_not_a_raw_h1_or_header_include(self):
        for rel in DETAILS:
            with self.subTest(template=rel):
                text = self.text(rel)
                self.assertIn("{% block page_title %}", text)
                self.assertIn("{% block detail_main %}", text)
                for forbidden in ("<h1", "components/page_header.html", "{% block content %}"):
                    self.assertNotIn(forbidden, text, forbidden)

    def test_nothing_is_rendered_outside_a_block(self):
        for rel in DETAILS:
            with self.subTest(template=rel):
                stripped = BLOCK.sub("", self.text(rel))
                stripped = re.sub(r"\{%\s*(extends|load)\b[^%]*%\}|\{#.*?#\}", "", stripped, flags=re.S)
                self.assertEqual(stripped.strip(), "", f"محتوى خارج الفتحات: {stripped.strip()[:80]}")

    def test_action_forms_and_their_gates_are_preserved_verbatim(self):
        for rel, needles in DETAILS.items():
            with self.subTest(template=rel):
                text = self.text(rel)
                for needle in needles:
                    self.assertIn(needle, text, needle)
                posts = len(re.findall(r'<form[^>]*method="post"', text))
                self.assertEqual(text.count("{% csrf_token %}"), posts, "نموذج POST بلا csrf")

    def test_block_scoped_variables_are_defined_in_the_block_that_uses_them(self):
        """متغير `{% ... as x %}` محصور بفتحته: تعريفه في فتحة واستعماله في أخرى يُسقط بوابة الصلاحية بصمت (فتختفي النماذج)."""
        for rel in DETAILS:
            with self.subTest(template=rel):
                blocks = BLOCK.findall(self.text(rel))
                defined_where = {}
                for name, body in blocks:
                    for var in DEFINE.findall(body):
                        defined_where.setdefault(var, set()).add(name)
                for name, body in blocks:
                    for var, homes in defined_where.items():
                        if name in homes:
                            continue
                        used = re.search(rf"(?<![\w.'\"]){re.escape(var)}(?![\w'\"])", re.sub(r"\{%[^%]*%\}|\{\{[^}]*\}\}", lambda m: m.group(0) if var in m.group(0) else "", body))
                        self.assertIsNone(used, f"المتغير {var} معرَّف في {sorted(homes)} ومستعمل في فتحة {name}")
