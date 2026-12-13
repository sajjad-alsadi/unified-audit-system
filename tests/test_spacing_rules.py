"""
حارس المسافات والتباعد (docs/spacing-system.md — وثيقة ملزمة).

يفحص القواعد الجوهرية:
1. العناصر المخفية (htmx-indicator) تُخفى بـ display ولا تُحسب مساحة عند السكون (§7).
2. سلّم المسافات --space-* معلن في tokens.css (§2).
3. زر «تصدير XLSX/Excel» في كل قائمة يحمل الصنف uas-end أعلى يسار النتائج (§8).
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
TOKENS = ROOT / "static/css/tokens.css"
APP_CSS = ROOT / "static/css/app.css"
TEMPLATES = ROOT / "templates"

EXPORT_LABELS = ("تصدير XLSX", "تصدير Excel")


class SpacingRulesTests(SimpleTestCase):
    def test_indicators_hidden_by_display_not_opacity(self):
        css = APP_CSS.read_text(encoding="utf-8")
        # السكون: display:none يزيل العنصر من التدفق (القاعدة §7)
        self.assertRegex(css, r"\.htmx-indicator\{display:none\}")
        # أثناء الطلب: إظهار الكتلي، وinline-flex للدوّّارة السطرية
        self.assertRegex(css, r"\.htmx-request \.htmx-indicator[^{]*\{display:block\}")
        self.assertRegex(css, r"\.htmx-request \.uas-spinner\.htmx-indicator[^{]*\{display:inline-flex\}")
        # لا يبقى إخفاء بالشفافية وحدها للعناصر المخفية (كان سبب «الفراغ الأبيض»)
        self.assertNotIn(".htmx-indicator{opacity:0}", css)
        self.assertNotIn(".uas-skeleton.htmx-indicator{opacity:0}", css)

    def test_spacing_scale_declared_in_tokens(self):
        css = TOKENS.read_text(encoding="utf-8")
        found = dict(re.findall(r"(--space-\d+)\s*:\s*([\d.]+rem)", css))
        expected = {
            "--space-1": ".25rem", "--space-2": ".5rem", "--space-3": ".75rem",
            "--space-4": "1rem", "--space-5": "1.25rem", "--space-6": "1.5rem",
            "--space-7": "2rem", "--space-8": "2.5rem", "--space-9": "3rem",
        }
        for name, value in expected.items():
            self.assertEqual(found.get(name), value, f"رمز المسافة {name} مفقود أو مغيَّر في tokens.css")

    def test_end_push_class_defined(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertRegex(css, r"\.uas-end\{margin-inline-start:auto\}")

    def test_export_buttons_pushed_to_inline_end(self):
        violations = []
        for p in TEMPLATES.rglob("*.html"):
            t = p.read_text(encoding="utf-8")
            for line in t.splitlines():
                for label in EXPORT_LABELS:
                    if label in line and "<a" in line:
                        if "uas-end" not in line:
                            violations.append(f"{p.relative_to(ROOT)}: {line.strip()[:120]}")
        self.assertFalse(violations, "أزرار التصدير في القوائم يجب أن تحمل الصنف uas-end (docs/spacing-system.md §8):\n" + "\n".join(violations))
