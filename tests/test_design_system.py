"""حارس الهوية البصرية (PRD 5 و10، وdocs/design-system.md).

يفشل الاختبار عند أي مخالفة جديدة قابلة للقياس. القوالب القديمة غير المُرحَّلة مسجّلة في
tests/design_baseline.json كحد أقصى للمخالفات (Ratchet): لا يجوز أن يزيد العدد، وعند
انخفاضه بعد ترحيل قالب يُحدَّث الملف:  UPDATE_DESIGN_BASELINE=1 python manage.py test tests.test_design_system
"""
import json
import os
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings

ROOT = Path(settings.BASE_DIR)
BASELINE = Path(__file__).with_name("design_baseline.json")
TOKENS = ROOT / "static/css/tokens.css"
APP_CSS = ROOT / "static/css/app.css"
BASECOAT = ROOT / "static/vendor/basecoat/basecoat.css"
GALLERY = "core/design_gallery.html"  # صفحة مطوّرين مستثناة من فحص الترجمة فقط
SHARED = {"base.html", "base_auth.html"}
# روابط مسموحة بقرار من المالك (2026-12-10): موقع شركة الساقي الرسمي في تذييل الصفحات —
# رابط تنقّل لا مورد محمَّل (لا CSS/JS/خطوط)، فلا تُخَلّ بيئة العمل المعزولة.
EXTERNAL_URL_ALLOWLIST = ("https://alsaqi.iq",)


def is_allowlisted_external(match: str) -> bool:
    """مطابقة الأصل بدقة: المضيف نفسه أو مسار تحته حصراً (لا نطاقات منتحلة كالنطاق الفرعي المزيف)."""
    found = re.search(r"https?://[^\"'\s)]*", match)
    if not found:
        return False
    url = found.group(0)
    return any(url == allowed or url.startswith(allowed + "/") for allowed in EXTERNAL_URL_ALLOWLIST)

EXPECTED_TOKENS = {  # قيم PRD 10.2 و4.2.2 — تغييرها يستلزم قراراً معتمداً
    "--color-primary": "#127d8e", "--color-primary-strong": "#0e6573", "--color-accent": "#5bc2d1",
    "--color-on-accent": "#0b3b44", "--color-text": "#1f2933", "--color-tint": "#e8f6f8",
    "--color-surface": "#ffffff", "--risk-critical": "#ee0000", "--risk-high": "#ffc000",
    "--risk-medium": "#ffff00", "--risk-low": "#92d050", "--risk-very-low": "#00b050",
}

STRIP_TRANSLATE = [
    re.compile(r"\{#.*?#\}", re.S),
    re.compile(r"<a\b[^>]*\blang=\"ar\"[^>]*>.*?</a>", re.S),  # اسم اللغة بلغتها (العربية)
    re.compile(r"\{%\s*comment\s*%\}.*?\{%\s*endcomment\s*%\}", re.S),
    re.compile(r"\{%\s*blocktrans(?:late)?\b.*?%\}.*?\{%\s*endblocktrans(?:late)?\s*%\}", re.S),
    re.compile(r"\{%\s*(?:translate|trans)\s+(?:\"[^\"]*\"|'[^']*')[^%]*%\}"),
]
ARABIC = re.compile(r"[\u0600-\u06FF]")


def template_files():
    files = list((ROOT / "templates").rglob("*.html"))
    files += [p for p in (ROOT / "apps").rglob("*.html")]
    return sorted(files)


def rel(p):
    return p.relative_to(ROOT).as_posix()


def defined_classes():
    names = set()
    for css in (TOKENS, APP_CSS, BASECOAT):
        names |= set(re.findall(r"\.(-?[_a-zA-Z][\w-]*)", css.read_text(encoding="utf-8")))
    return names


def used_classes(text):
    out = set()
    for value in re.findall(r'class="([^"]*)"', text):
        value = re.sub(r"\{\{.*?\}\}|\{%.*?%\}", " ", value)
        for tok in value.split():
            if tok and not tok.endswith("-") and "{" not in tok and "}" not in tok:
                out.add(tok)
    return out


def collect():
    defined = defined_classes()
    res = {k: {} for k in ("inline_style", "hex_color", "undefined_class", "external_url", "hardcoded_arabic", "no_extends")}

    def add(rule, path, n):
        if n:
            res[rule][rel(path)] = n

    for p in template_files():
        t = p.read_text(encoding="utf-8")
        name = p.relative_to(ROOT / "templates").as_posix() if (ROOT / "templates") in p.parents else p.name
        add("inline_style", p, len(re.findall(r"\sstyle\s*=", t)))
        add("hex_color", p, len(re.findall(r"(?<![\w&])#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b(?![\w-])", re.sub(r"\{#.*?#\}", "", t))))
        add("undefined_class", p, len(used_classes(t) - defined))
        ext = re.findall(r"""(?:src|href|action)\s*=\s*["']https?://[^"']*""", t) + re.findall(r"url\(\s*[\"']?https?://", t)
        add("external_url", p, len([e for e in ext if "w3.org" not in e and not is_allowlisted_external(e)]))
        if name != GALLERY:
            stripped = t
            for rx in STRIP_TRANSLATE:
                stripped = rx.sub("", stripped)
            add("hardcoded_arabic", p, len(ARABIC.findall(stripped)))
        is_page = "components" not in p.parts and not p.name.startswith("_") and name not in SHARED
        if is_page and "{% extends" not in t:
            add("no_extends", p, 1)
    # قوالب PDF المُصدَّرة (PRD 10.5): هوية نموذج الشركة مستقلة — يُسمح فيها بـ hex
    # (#00CED1 للعناوين + درجات الخطورة + Noto Naskh Arabic) وstyle داخلي، ويُفحص
    # فقط منع الموارد الخارجية (لا CDN).
    for p in (ROOT / "templates_pdf").rglob("*.html"):
        t = p.read_text(encoding="utf-8")
        ext = re.findall(r"""(?:src|href|action)\s*=\s*["']https?://[^"']*""", t) + re.findall(r"url\(\s*[\"']?https?://", t)
        add("external_url", p, len([e for e in ext if "w3.org" not in e]))
    for p in (APP_CSS,):  # app.css لا يحوي أي لون hex؛ القيم في tokens.css
        add("hex_color", p, len(re.findall(r"#[0-9a-fA-F]{3,8}\b", p.read_text(encoding="utf-8"))))
    return res


class DesignGuardrailTests(SimpleTestCase):
    def test_tokens_match_prd(self):
        css = TOKENS.read_text(encoding="utf-8")
        found = {k: v.strip().lower() for k, v in re.findall(r"(--[\w-]+)\s*:\s*(#[0-9a-fA-F]{6})", css)}
        for name, value in EXPECTED_TOKENS.items():
            self.assertEqual(found.get(name), value, f"{name} يخالف PRD (المتوقع {value})")

    def test_assets_are_local_and_present(self):
        css = TOKENS.read_text(encoding="utf-8")
        self.assertNotRegex(css, r"https?://")
        for f in re.findall(r'url\("\.\./fonts/([^"]+)"\)', css):
            self.assertTrue((ROOT / "static/fonts" / f).exists(), f"ملف خط مفقود: {f}")
        self.assertGreaterEqual(len(re.findall(r"@font-face", css)), 6)
        for f in ("img/logo-full.png", "img/logo-icon.png", "img/favicon.png", "vendor/htmx.min.js",
                  "vendor/basecoat/basecoat.css", "vendor/basecoat/LICENSE-basecoat.md", "js/app.js"):
            self.assertTrue((ROOT / "static" / f).exists(), f"أصل مفقود: {f}")
        self.assertNotRegex(BASECOAT.read_text(encoding="utf-8"), r"url\(\s*[\"']?https?://")

    def test_otp_group_keeps_row_direction(self):
        # قاعدة Basecoat الطبقية `.field > [role=group]` تفرض flex-direction:column؛
        # قاعدتنا غير الطبقية يجب أن تعلن row صراحة وإلا ترتصّ مربعات OTP عموديًا.
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertRegex(css, r"\.field \.uas-otp\{[^}]*flex-direction:row")

    def test_no_new_design_violations(self):
        current = collect()
        if os.environ.get("UPDATE_DESIGN_BASELINE"):
            BASELINE.write_text(json.dumps(current, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            return
        base = json.loads(BASELINE.read_text(encoding="utf-8"))
        worse, better = [], []
        for rule in current.keys() | base.keys():
            cur, old = current.get(rule, {}), base.get(rule, {})
            for f in cur.keys() | old.keys():
                if cur.get(f, 0) > old.get(f, 0):
                    worse.append(f"{rule}: {f} ({old.get(f, 0)} ← {cur.get(f, 0)})")
                elif cur.get(f, 0) < old.get(f, 0):
                    better.append(f"{rule}: {f} ({old.get(f, 0)} → {cur.get(f, 0)})")
        self.assertFalse(worse, "مخالفات جديدة للهوية البصرية (docs/design-system.md):\n" + "\n".join(sorted(worse)))
        self.assertFalse(better, "انخفضت المخالفات؛ حدّث الحد الأقصى بتشغيل UPDATE_DESIGN_BASELINE=1:\n" + "\n".join(sorted(better)))


A11Y_EXEMPT = {"core/design_gallery.html"}  # صفحة مطوّرين مرجعية خارج قاعدة الوصولية


class A11yGuardrailTests(SimpleTestCase):
    """حارس وصولية الجداول والتنبيهات (docs/design-system.md): th scope + caption sr-only + إعلان الأخطاء بحيوية."""

    def test_data_tables_have_scope_on_th(self):
        violations = []
        for p in template_files():
            if p.name == "design_gallery.html":
                continue
            t = p.read_text(encoding="utf-8")
            for m in re.finditer(r"<th(?![a-z])[^>]*>", t):
                if "scope=" not in m.group(0):
                    violations.append(f"{rel(p)}:{t[:m.start()].count(chr(10)) + 1}")
        self.assertEqual(violations, [], "رؤوس جداول بلا scope:\n" + "\n".join(violations))

    def test_data_tables_have_sr_only_caption(self):
        violations = []
        for p in template_files():
            if p.name == "design_gallery.html":
                continue
            t = p.read_text(encoding="utf-8")
            for m in re.finditer(r"<table\b[^>]*>(.*?)</table>", t, re.S):
                seg = m.group(1)
                if "<thead" in seg and "<caption" not in seg:
                    violations.append(f"{rel(p)}:{t[:m.start()].count(chr(10)) + 1}")
        self.assertEqual(violations, [], "جداول بلا caption:\n" + "\n".join(violations))

    def test_error_toast_announces_assertively(self):
        t = (ROOT / "templates/components/toast.html").read_text(encoding="utf-8")
        self.assertIn('variant == "error"', t)
        self.assertIn('role="alert"', t)
        self.assertIn('aria-live="polite"', t)


class DesignRenderTests(TestCase):
    def test_login_uses_design_system_assets(self):
        r = self.client.get("/login/")
        self.assertContains(r, "css/tokens.css")
        self.assertContains(r, "vendor/basecoat/basecoat.css")
        self.assertContains(r, "img/logo-full.png")

    def test_gallery_is_debug_only(self):
        with override_settings(DEBUG=True):
            r = self.client.get("/design/")
            self.assertContains(r, "uas-risk--critical")
            self.assertContains(r, "uas-risk--very-low")
        with override_settings(DEBUG=False):
            self.assertEqual(self.client.get("/design/").status_code, 404)


class MotionAndLayerTokensTests(SimpleTestCase):
    """الطبقة المشتركة للتفاعلات الدقيقة: متغيرات الحركة وسلّم الطبقات.

    القيم من design-system/unified-audit-system/MASTER.md (قسم 5 و6)؛ لا ألوان هنا.
    """

    EXPECTED_MOTION = {
        "--motion-fast": "150ms",
        "--motion-base": "200ms",
        "--motion-slow": "300ms",
        "--motion-max": "400ms",
        "--ease-out": "cubic-bezier(0,0,.2,1)",
        "--ease-in": "cubic-bezier(.4,0,1,1)",
    }
    EXPECTED_LAYERS = {
        "--z-topbar": "20",
        "--z-toolbar": "30",
        "--z-toast": "40",
        "--z-modal": "50",
        "--z-progress": "60",
        "--z-skip": "70",
    }

    def _tokens_compact(self):
        return re.sub(r"\s+", "", TOKENS.read_text(encoding="utf-8"))

    def test_motion_tokens_declared(self):
        css = self._tokens_compact()
        for name, value in self.EXPECTED_MOTION.items():
            self.assertIn(f"{name}:{value}", css, f"متغير الحركة {name} مفقود من tokens.css")

    def test_layer_tokens_declared(self):
        css = self._tokens_compact()
        for name, value in self.EXPECTED_LAYERS.items():
            self.assertIn(f"{name}:{value}", css, f"رمز الطبقة {name} مفقود من tokens.css")

    def test_app_css_uses_layer_tokens(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn("z-index:var(--z-skip)", css, "رابط تخطي المحتوى لا يستخدم سلّم الطبقات")
        self.assertIn("z-index:var(--z-toast)", css, "الإعتبار لا يستخدم سلّم الطبقات")
