"""ترحيل صفحات التفاصيل الأعلى مخاطرة (الجزء الثاني) إلى `layouts/detail.html` (P4-د2-ب، tasks/plan-ui-page-migration.md §2).

الملاحظة ورد الإدارة وملاحظة عميل التدقيق. **عزل `auditee` لا يمسّه الترحيل**: يفرضه الـview (`_get_auditee_visible_finding`
و`visible_findings`) لا القالب، فالقالب يبقى بلا أي بوابة جديدة، ونماذجه وبواباتها (`can_*` والمقارنة بالمُعِد) حرفية.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2] / "templates"

# القالب ← ما يجب أن يبقى فيه حرفياً (نماذج الإجراءات وبواباتها)
DETAILS = {
    "findings/finding_detail.html": [
        "findings:finding_edit", "findings:finding_submit", "findings:finding_archive", "findings:finding_approve",
        "findings:finding_return", "findings:finding_send_to_auditee", "findings:finding_extend_deadline",
        "responses:response_create", "responses:response_detail", "responses:response_review",
        "findings:recommendation_create", "findings:recommendation_edit", "findings:recommendation_archive",
        "findings:finding_repeat_clear", "findings:finding_repeat_set", "findings:followup_round_cancel",
        "findings:followup_round_create", "findings:finding_materiality", "findings:finding_tolerance",
        "findings:finding_hold_lift", "auditlog:object_history", "'auditlog.view'",
        "can_write_finding", "can_approve_finding", "can_send_finding", "can_respond", "can_review_response",
        "can_override_finding", "can_update_followup", "can_add_rounds",
        "user.id == finding.prepared_by_id", "user.id != finding.prepared_by_id",
        "data-hold-confirm", "data-confirm", "{% csrf_token %}",
    ],
    "responses/response_detail.html": [
        "responses:attachment_upload", "responses:attachment_download", "responses:attachment_delete",
        "can_manage", 'enctype="multipart/form-data"', "uas-deadline", "data-deadline", 'hx-boost="false"',
        "data-confirm", "{% csrf_token %}",
    ],
    "responses/auditee_finding_detail.html": [
        "responses:response_cancel", "responses:response_window_open", "responses:response_create",
        "can_open_window", "can_respond", "can_cancel", "response == pending_response", "response_form.errors",
        "uas-deadline", "data-deadline", "data-confirm", "{% csrf_token %}",
    ],
}

BLOCK = re.compile(r"\{%\s*block\s+(\w+)\s*%\}(.*?)\{%\s*endblock(?:\s+\w+)?\s*%\}", re.S)
# متغيرات `... as name` (has_permission/translate/with) محصورة بفتحتها في Django
DEFINE = re.compile(r"\bas\s+(\w+)\s*%\}")


class DetailMigrationD2bTests(SimpleTestCase):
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
