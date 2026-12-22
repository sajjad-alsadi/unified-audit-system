"""كل نموذج وارث لـ`layouts/form.html` يحمل حارس البيانات غير المحفوظة (tasks/plan-dirty-guard.md، قرار المالك).

كان 11 من 17 نموذجاً بلا حارس لأن P4 حفظ السمات كما كانت (تغيير السلوك قرار مستقل)؛ اعتمد المالك إضافته للجميع **بلا استثناء**
(بما فيها تغيير كلمة المرور ونموذجا الرفع)، فقائمة الاستثناء فارغة عمداً: أي إضافة إليها تحتاج قراراً جديداً.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2] / "templates"
DEFAULT_ATTRS = "data-dirty-guard"  # الافتراضي في فتحة form_attrs من layouts/form.html
EXEMPT = {}  # قالب ← سبب مكتوب؛ فارغة بقرار المالك


def form_templates():
    for path in sorted(ROOT.rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        if re.search(r'\{%\s*extends\s+"layouts/form\.html"\s*%\}', text):
            yield str(path.relative_to(ROOT)), text


class DirtyGuardCoverageTests(SimpleTestCase):
    def test_every_form_page_carries_the_dirty_guard(self):
        count = 0
        for rel, text in form_templates():
            count += 1
            with self.subTest(template=rel):
                block = re.search(r"\{%\s*block form_attrs\s*%\}(.*?)\{%\s*endblock(?:\s+\w+)?\s*%\}", text, re.S)
                attrs = set(block.group(1).split()) if block else set(DEFAULT_ATTRS.split())
                if rel in EXEMPT:
                    self.assertNotIn("data-dirty-guard", attrs, f"استثناء قديم لم يعد لازماً: {EXEMPT[rel]}")
                else:
                    self.assertIn("data-dirty-guard", attrs, "نموذج بلا حارس البيانات غير المحفوظة")
        self.assertEqual(count, 20, "تغيّر عدد النماذج الوارثة؛ حدّث الاختبار عمداً")

    def test_the_exemption_list_stays_empty(self):
        self.assertEqual(EXEMPT, {}, "القائمة فارغة بقرار المالك؛ إضافة استثناء تحتاج قراراً جديداً")
