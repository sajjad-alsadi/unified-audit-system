"""زر إظهار كلمة المرور له مصدر واحد: `components/password_toggle.html` (tasks/plan-remaining-work.md S1-B).

كان الوسم نفسه منسوخاً يدوياً في صفحتي الدخول وإعادة الضبط؛ نسخة إضافية تنحرف عن المكوّن (تسمية/aria/سلوك)
فيُحرَس البنيان في مكان واحد: لا قالب يكتب `data-pw-toggle` سوى المكوّن.
"""
from pathlib import Path

from django.test import SimpleTestCase

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
COMPONENT = TEMPLATES / "components" / "password_toggle.html"


class PasswordToggleSingleSourceTests(SimpleTestCase):
    def test_only_the_component_writes_the_toggle_markup(self):
        offenders = [
            path.relative_to(TEMPLATES).as_posix()
            for path in sorted(TEMPLATES.rglob("*.html"))
            if path != COMPONENT and "data-pw-toggle" in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(offenders, [], "اشرح الزر بتضمين components/password_toggle.html لا بنسخ وسمه")

    def test_the_component_exists_and_is_the_toggle(self):
        self.assertIn("data-pw-toggle", COMPONENT.read_text(encoding="utf-8"))
