"""توزيع الأزرار (tasks/plan-ui-actions-back-nav.md، المرحلتان 3 و4): قواعد ساكنة على كل القوالب.

عدد الأزرار الرئيسية في الشاشة المعروضة يحرسه فحص المتصفح `multiple_primary_buttons` (صفر في المصفوفة).
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
FILES = {str(p.relative_to(TEMPLATES)): p.read_text(encoding="utf-8") for p in sorted(TEMPLATES.rglob("*.html"))}
CELL = re.compile(r"<td\b[^>]*>(?:(?!</td>).)*</td>", re.S)
TAG = r"<(?:a|button|summary)\b(?:[^>%{]|\{%[^%]*%\}|\{(?!%))*>"


class ActionPlacementTests(SimpleTestCase):
    def test_row_actions_are_never_primary(self):
        """زر الصف يتكرر بعدد الصفوف، فلا يكون رئيسياً (إلا تأكيداً داخل نموذج مطويّ)."""
        for name, text in FILES.items():
            for cell in CELL.findall(text):
                visible = re.sub(r"</summary>.*?</details>", "", cell, flags=re.S)
                self.assertNotRegex(visible, r'<(a|button)\b[^\n]*class="btn"[^>\n]*data-variant="primary"', name)

    def test_row_actions_are_small_buttons_in_one_group(self):
        for name, text in FILES.items():
            for cell in CELL.findall(text):
                if "<form" not in cell or "col-actions" not in cell:
                    continue
                with self.subTest(template=name):
                    self.assertIn("uas-rowactions", cell)
                    self.assertNotIn("linklike", cell)
                    for tag in re.findall(TAG, cell):
                        if 'class="btn"' in tag:
                            self.assertIn('data-size="sm"', tag)

    def test_cancelling_a_confirmation_is_the_quiet_choice(self):
        cancel = re.search(r"<button[^>]*data-confirm-cancel>", FILES["components/confirm.html"])[0]
        self.assertIn('data-variant="outline"', cancel)

    def test_buttons_that_cancel_or_delete_a_record_are_red(self):
        for name, text in FILES.items():
            for tag, label in re.findall(rf"({TAG})\{{% translate \"((?:تأكيد )?(?:ال)?(?:إلغاء|حذف|سحب|رفض)[^\"]*)\" %\}}</(?:button|summary)>", text):
                if any(k in tag for k in ("data-confirm-cancel", "data-leave", "data-editor", "data-preview", "data-bulk")):
                    continue  # إغلاق نافذة لا مساس بسجل
                with self.subTest(template=name, label=label):
                    self.assertIn('data-variant="destructive"', tag)

    def test_embedded_forms_use_the_field_component(self):
        for name, text in FILES.items():
            if name == "core/design_gallery.html":
                continue  # المعرض يذكر as_p في شرحه
            self.assertNotRegex(text, r"\{\{[^}]*\.as_(p|div|table)\b", name)

    def test_rcm_add_forms_are_folded_behind_their_buttons(self):
        text = FILES["rcm/version_detail.html"]
        for kind in ("procedure", "control", "risk"):
            before = text[: text.index(f'name="kind" value="{kind}"')]
            self.assertGreater(before.count("<details"), before.count("</details>"), kind)

    def test_plan_items_become_labelled_cards_on_mobile(self):
        text = FILES["planning/plan_detail.html"]
        table = text[text.index("بنود الخطة\" %}</caption>") - 80 :].split("</table>")[0]
        self.assertIn("uas-cards", table)
        self.assertEqual(table.count("data-label="), 7)
