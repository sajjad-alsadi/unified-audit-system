"""لا رموز PRD الداخلية في نصوص الواجهة (tasks/plan-prd-code-leak.md؛ AGENTS §5: «رسائل المستخدم لا تحوي رموز PRD الداخلية»).

مثال التسريب: «إرشاد فقط: يُقترح 95% — لا تُحفظ قيمة قبل اختيارك (D-15)». الرمز `D-15` معرّف قرار داخلي في وثيقة المتطلبات لا معنى له للمستخدم.

يمسح هذا الحارس كل نص عربي ظاهر: ثوابت النصوص في `apps/**/*.py` (عبر AST فتُستثنى التعليقات وسلاسل التوثيق) ونصوص القوالب خارج التعليقات،
ويفشل مسمّياً الملف والسطر والنص عند أي رمز داخلي. المستثنى بقصد: معرض التصميم `/design/` (مطوِّرون في DEBUG فقط)، والهجرات، والاختبارات.
"""
import ast
import re
from pathlib import Path

from django.test import SimpleTestCase
from django.urls import reverse

from tests.test_sampling import SamplingBaseCase, _login_client

ROOT = Path(__file__).resolve().parent.parent
ARABIC = re.compile(r"[\u0600-\u06FF]")

# معرّفات قرارات/بنود/مراحل داخلية: D-15 وD11 وM7-01 و§4.7 وPRD وأرقام بنود بين قوسين (4.2.1-5) و(ق8) وأرقام السياسات POL-IS05
INTERNAL_CODE = re.compile(
    r"\bD-?\d{1,2}\b|\bM\d-\d{2}\b|§\s?\d|\bPRD\b|\(\s*\d+\.\d+(?:\.\d+)?(?:-\d+)?\s*\)|\(\s*ق\d+\s*\)|\bPOL-[A-Z]+\d+\b"
)

EXEMPT_TEMPLATES = {"templates/core/design_gallery.html"}
TEMPLATE_COMMENTS = re.compile(r"\{#.*?#\}|\{%\s*comment\s*%\}.*?\{%\s*endcomment\s*%\}|<!--.*?-->", re.S)


def _docstring_ids(tree):
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def python_leaks():
    leaks = []
    for path in sorted((ROOT / "apps").rglob("*.py")):
        parts = path.relative_to(ROOT / "apps").parts
        if "migrations" in parts or "tests" in parts or path.name.startswith("test_"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = _docstring_ids(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                if ARABIC.search(node.value) and INTERNAL_CODE.search(node.value):
                    leaks.append((path.relative_to(ROOT).as_posix(), node.lineno, node.value.strip()))
    return leaks


def template_leaks():
    leaks = []
    for path in sorted((ROOT / "templates").rglob("*.html")):
        rel = path.relative_to(ROOT).as_posix()  # بفواصل «/» على كل الأنظمة (Windows يعطي «\\» فلا يطابق الاستثناء)
        if rel in EXEMPT_TEMPLATES:
            continue
        text = TEMPLATE_COMMENTS.sub(lambda m: "\n" * m.group(0).count("\n"), path.read_text(encoding="utf-8"))
        for number, line in enumerate(text.splitlines(), 1):
            if ARABIC.search(line) and INTERNAL_CODE.search(line):
                leaks.append((rel, number, line.strip()[:200]))
    return leaks


class NoInternalCodesInUiTextTests(SimpleTestCase):
    def test_scanners_find_the_known_examples(self):
        # قبل الإصلاح: المثال الذي أبلغ عنه المالك ضمن نتائج القوالب (D-15)؛ وبعده يُثبَّت أن الماسح يلتقط النمط نفسه
        self.assertTrue(INTERNAL_CODE.search("إرشاد فقط: يُقترح 95% — لا تُحفظ قيمة قبل اختيارك (D-15)."))
        for sample in ("(M7-01/D-12)", "مؤشرات §4.7", "وفق PRD §8.5", "(4.2.1-5)", "الإلغاء حالة (ق8)", "(PRD D11/POL-IS05)"):
            with self.subTest(sample=sample):
                self.assertTrue(INTERNAL_CODE.search(sample))
        for clean in ("مستوى الثقة (%)", "حجم العينة 95%", "الإصدار 0.6.6", "رقم الهاتف 07701234567"):
            with self.subTest(clean=clean):
                self.assertFalse(INTERNAL_CODE.search(clean))

    def test_python_user_text_has_no_internal_codes(self):
        leaks = python_leaks()
        self.assertEqual(leaks, [], "رموز داخلية في نصوص عربية ظاهرة:\n" + "\n".join(f"  {p}:{n}: {t}" for p, n, t in leaks))

    def test_template_user_text_has_no_internal_codes(self):
        leaks = template_leaks()
        self.assertEqual(leaks, [], "رموز داخلية في نصوص القوالب:\n" + "\n".join(f"  {p}:{n}: {t}" for p, n, t in leaks))


class SamplingPageHintsTests(SamplingBaseCase):
    """المثال الذي أبلغ عنه المالك: صفحة تشغيل العينة لا تعرض `(D-15)` بالعربية ولا بالإنكليزية، وتبقى عبارة الإرشاد."""

    def test_confidence_and_margin_hints_show_without_internal_codes(self):
        _login_client(self.client, "smp_head")
        # ملاحظة: عبارات الإرشاد في القالب تحوي «%» فتُبحث في كتالوج الإنكليزية بصيغة «%%» (Django يضاعف النسبة)، وهي مخزَّنة بـ«%» مفردة
        # (قصور ترجمة سابق مستقل عن هذه الشريحة، مسجَّل في التقرير)، فتبقى عربية في الصفحة الإنكليزية؛ لذا يُثبَت نص الإرشاد بالعربية فقط ونفي الرمز بالاثنتين.
        for prefix in ("", "/en"):
            with self.subTest(prefix=prefix):
                html = self.client.get(prefix + reverse("sampling:run_create", args=[self.engagement.pk])).content.decode()
                if not prefix:
                    self.assertIn("إرشاد فقط", html)
                self.assertNotIn("D-15", html)
                self.assertNotRegex(html, r"\(\s*D-?\d+\s*\)")
