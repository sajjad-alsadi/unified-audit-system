"""ترحيل صفحات التفاصيل إلى `layouts/detail.html` (P4-د1، tasks/plan-ui-page-migration.md §2).

الهيكل يملك الرأس وشريط الحالة والإيقاع؛ القالب يملأ الفتحات فقط. **نماذج الإجراءات وبواباتها حرفية**:
أي action أو بوابة صلاحية (`has_permission`/`can_*`) تُحفظ في القالب كما كانت، فالترحيل عرض لا صلاحيات.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2] / "templates"

# القالب ← ما يجب أن يبقى فيه حرفياً (نماذج الإجراءات وبواباتها)
DETAILS = {
    "auditlog/log_detail.html": [],
    "auditlog/object_history.html": [],
    "reports/distribution_password.html": ["reports:distribution_download", "hx-boost=\"false\""],
    "sampling/run_detail.html": ["sampling:run_reproduce", "'sampling.execute'", "{% csrf_token %}"],
    "txn_analysis/batch_detail.html": ["txn_analysis:batch_commit", "txn_analysis:exemption_convert", "can_commit", "data-confirm", "data-hold-confirm", "{% csrf_token %}"],
    "universe/entity_detail.html": [
        "universe:entity_edit", "universe:assessment_create", "universe:entity_toggle_active", "universe:entity_delete",
        "universe:assessment_approve", "'universe.manage'", "data-confirm", "{% csrf_token %}",
    ],
}


class DetailMigrationTests(SimpleTestCase):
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
                stripped = re.sub(r"\{%\s*block\s+(\w+)\s*%\}.*?\{%\s*endblock(?:\s+\w+)?\s*%\}", "", self.text(rel), flags=re.S)
                stripped = re.sub(r"\{%\s*(extends|load)\b[^%]*%\}|\{#.*?#\}", "", stripped, flags=re.S)
                self.assertEqual(stripped.strip(), "", f"محتوى خارج الفتحات: {stripped.strip()[:80]}")

    def test_action_forms_and_their_gates_are_preserved_verbatim(self):
        for rel, needles in DETAILS.items():
            with self.subTest(template=rel):
                text = self.text(rel)
                for needle in needles:
                    self.assertIn(needle, text, needle)
                if "<form" in text:
                    self.assertEqual(text.count("{% csrf_token %}"), len(re.findall(r'<form[^>]*method="post"', text)), "نموذج POST بلا csrf")

    def test_entity_actions_follow_the_button_placement_rule(self):
        """قاعدة Q8 (docs/design-system.md): الهدّام آخر المجموعة فلا يجاور الرئيسي، و«الرجوع» لا يكون primary.

        كشفت المصفوفة G4 (`destructive_next_to_primary`) أن نقل أزرار «كيان التدقيق» إلى رأس الصفحة وضع «حذف» بجوار أزرار رئيسية.
        """
        text = self.text("universe/entity_detail.html")
        actions = re.search(r"\{% block page_actions %\}(.*?)\{% endblock %\}", text, re.S).group(1)
        delete_at = actions.index("universe:entity_delete")
        for other in ("universe:entity_edit", "universe:assessment_create", "universe:entity_toggle_active", "universe:entity_list"):
            self.assertLess(actions.index(other), delete_at, f"{other} يجب أن يسبق زر الحذف (الهدّام آخراً)")
        back = re.search(r"<a[^>]*href=\"\{% url 'universe:entity_list' %\}\"[^>]*>", actions).group(0)
        self.assertIn('data-variant="outline"', back)
        self.assertNotIn('data-variant="primary"', back)
