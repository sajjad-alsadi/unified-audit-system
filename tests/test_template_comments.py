"""
حارس ضد تسرّب تعليقات قوالب Django متعددة الأسطر إلى HTML.

تعليق {# ... #} في Django لا يُحذف إلا إذا فُتح وأُغلق في نفس السطر؛ فإذا امتدّ لأكثر
من سطر مرَّر محرك القوالب نصه حرفيًا إلى HTML الظاهر للمستخدم (انظر PR #89).

1. فحص كل قوالب templates/ وtemplates_pdf/ وapps/ (بنفس نطاق اكتشاف القوالب في
   test_template_responsive وtest_design_system): يُمنع أي {# لا يُغلق في نفس السطر.
2. تصيير فعلي للقالبين المعنيين سابقًا والتحقق من خلوّ الناتج من {# و#}.
"""
from pathlib import Path
from django.conf import settings
from django.template.loader import get_template, render_to_string
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
TEMPLATE_ROOTS = (ROOT / "templates", ROOT / "templates_pdf", ROOT / "apps")
COMMENT_OPEN = "{#"
COMMENT_CLOSE = "#}"


def template_files():
    """نطاق القوالب نفسه المستخدم في test_template_responsive وtest_design_system، بلا تكرار."""
    files = []
    for root in TEMPLATE_ROOTS:
        files.extend(root.rglob("*.html"))
    return sorted(dict.fromkeys(files))


def unclosed_comment_lines(text):
    """أسطر فيها {# بلا #} في نفس السطر — وهي التي يمرّرها Django كنص حرفي."""
    flagged = []
    for number, line in enumerate(text.splitlines(), 1):
        rest = line
        while True:
            start = rest.find(COMMENT_OPEN)
            if start == -1:
                break
            end = rest.find(COMMENT_CLOSE, start + len(COMMENT_OPEN))
            if end == -1:
                flagged.append(number)
                break
            rest = rest[end + len(COMMENT_CLOSE):]
    return flagged


class MultilineCommentScanTests(SimpleTestCase):
    def test_no_multiline_template_comments(self):
        offenders = []
        for path in template_files():
            for line in unclosed_comment_lines(path.read_text(encoding="utf-8")):
                    offenders.append(f"{path.relative_to(ROOT).as_posix()}:{line}")
        self.assertEqual(offenders, [])

    def test_scanner_flags_multiline_but_not_single_line(self):
        single_line = "{% load i18n %}{# توثيق أحادي السطر #}<div></div>"
        multiline = "{% load i18n %}{# توثيق يمتد،\nإلى سطر ثانٍ #}<div></div>"
        self.assertEqual(unclosed_comment_lines(single_line), [])
        self.assertEqual(unclosed_comment_lines(multiline), [1])


class AffectedComponentRenderTests(SimpleTestCase):
    def assert_no_leaked_comment(self, html):
        self.assertNotIn(COMMENT_OPEN, html)
        self.assertNotIn(COMMENT_CLOSE, html)

    def test_skeleton_renders_without_comment_leakage(self):
        for variant in ("table", "cards", "chart"):
            with self.subTest(variant=variant):
                html = render_to_string("components/skeleton.html", {"variant": variant, "rows": "12345"})
                self.assert_no_leaked_comment(html)
                self.assertIn("uas-skeleton", html)

    def test_empty_state_renders_without_comment_leakage(self):
        contexts = [
            {"text": "لا توجد نتائج"},
            {"text": "لا توجد نتائج", "variant": "filtered", "clear_url": "/clear"},
            {"text": "ابدأ", "action_url": "/start", "action_label": "ابدأ بـ"},
        ]
        for context in contexts:
            with self.subTest(**context):
                html = render_to_string("components/empty_state.html", context)
                self.assert_no_leaked_comment(html)
                self.assertIn("uas-empty", html)

    def test_affected_components_compile_and_render(self):
        for name in ("components/skeleton.html", "components/empty_state.html"):
            with self.subTest(name=name):
                self.assert_no_leaked_comment(get_template(name).render({}))
