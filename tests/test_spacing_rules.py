"""
حارس المسافات والتباعد (docs/spacing-system.md — وثيقة ملزمة).

التغطية التسع المطلوبة:
1. حاوية تخطيط صحيحة (uas-actions) لكل زر تصدير — بنيويًا وسلوكيًا.
2. ترتيب زر التصدير بعد التبويبات داخل الحاوية نفسها (نهاية الصف).
3. عدم قبول uas-end خارج حاوية uas-actions.
4. سلامة RTL/LTR: خصائص منطقية (margin-inline-start) بلا خصائص فيزيائية.
5. اكتشاف قيم مسافات جديدة خارج سلّم --space-* وقيم الترحيل الموثقة (§6).
6. إخفاء مؤشرات HTMX عند السكون بـ display:none (لا opacity).
7. إظهار المؤشرات أثناء الطلب (display:block / inline-flex).
8. تأخير ظهور الهيكل العظمي 300ms.
9. عدم وجود فراغ غير مقصود: لا .htmx-request عند السكون، والفصل بين
   الفلاتر والنتائج من gap شبكة uas-main حصراً (بلا margin مزدوج).

فحوص السلوك الفعلي (لا مجرد وجود الصنف) تُصيَّر الصفحات عبر عميل Django
وتُحلَّل شجرة HTML الناتجة.
"""
import re
from html.parser import HTMLParser
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from tests.base import TEST_PASSWORD, enable_mfa, make_user, totp_now

ROOT = Path(settings.BASE_DIR)
TOKENS = ROOT / "static/css/tokens.css"
APP_CSS = ROOT / "static/css/app.css"
TEMPLATES = ROOT / "templates"

EXPORT_LABELS = ("تصدير XLSX", "تصدير Excel")

SCALE = {".25rem", ".5rem", ".75rem", "1rem", "1.25rem", "1.5rem", "2rem", "2.5rem", "3rem"}
MIGRATION = {
    ".35rem", ".4rem", ".6rem", ".625rem", ".85rem", ".875rem", ".9rem",
    "1.1rem", "1.75rem", "2.25rem", "2.75rem", "4.75rem",
}
ALLOWED_SPACING = SCALE | MIGRATION
GOVERNED_SELECTORS = re.compile(
    r"(uas-main|uas-filters|uas-actions|uas-tabs|uas-end|uas-skeleton|uas-spinner|htmx-indicator)"
)

VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class LayoutTreeParser(HTMLParser):
    """شجرة عناصر مبسطة لفحص الحاويات وترتيب الأبناء في HTML مُصيَّر أو قالب."""

    def __init__(self):
        super().__init__()
        self.roots = []
        self.stack = []
        self.nodes = []
        self._anchor = None

    def handle_starttag(self, tag, attrs):
        classes = ""
        for key, value in attrs:
            if key == "class" and value:
                classes = value
        node = {"tag": tag, "classes": set(classes.split()), "children": [], "parent": None, "text": []}
        if self.stack:
            node["parent"] = self.stack[-1]
            self.stack[-1]["children"].append(node)
        else:
            self.roots.append(node)
        self.nodes.append(node)
        if tag == "a":
            self._anchor = node
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag:
                if self.stack[i]["tag"] == "a":
                    self._anchor = None
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self._anchor is not None and self.stack and self.stack[-1] is self._anchor:
            self._anchor["text"].append(data)


def parse_layout(html):
    parser = LayoutTreeParser()
    parser.feed(html)
    parser.close()
    return parser


def find_export_anchors(parser):
    """مراسِ التصدير: <a> نصه يحوي أحد ألفاظ التصدير المعتمدة."""
    return [
        node for node in parser.nodes
        if node["tag"] == "a" and any(label in "".join(node["text"]) for label in EXPORT_LABELS)
    ]


def nearest_ancestor_with_class(node, cls):
    current = node["parent"]
    while current is not None:
        if cls in current["classes"]:
            return current
        current = current["parent"]
    return None


def assert_export_layout(container, anchor, failures, where):
    """التحقق السلوكي: الزر آخر عنصر في حاوية uas-actions، وبعد التبويبات إن وُجدت."""
    if container is None:
        failures.append(f"{where}: زر التصدير خارج حاوية uas-actions")
        return
    siblings = container["children"]
    if not siblings or siblings[-1] is not anchor:
        failures.append(f"{where}: زر التصدير ليس آخر عنصر في حاوية uas-actions (ترتيب DOM خاطئ)")
    anchor_index = siblings.index(anchor)
    for tab_index, sibling in enumerate(siblings):
        if "uas-tabs" in sibling["classes"] and anchor_index < tab_index:
            failures.append(f"{where}: زر التصدير يسبق التبويبات في ترتيب DOM")


class SpacingRulesStaticTests(SimpleTestCase):
    """فحوص CSS والقوالب (بلا قاعدة بيانات)."""

    def test_1_indicators_hidden_by_display_not_opacity(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertRegex(css, r"\.htmx-indicator\{display:none\}")
        self.assertNotIn(".htmx-indicator{opacity:0}", css)
        self.assertNotIn(".uas-skeleton.htmx-indicator{opacity:0}", css)

    def test_2_indicators_shown_during_request(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertRegex(css, r"\.htmx-request \.htmx-indicator,\.htmx-request\.htmx-indicator\{display:block\}")
        self.assertRegex(
            css,
            r"\.htmx-request \.uas-spinner\.htmx-indicator,\.htmx-request\.htmx-indicator\.uas-spinner\{display:inline-flex\}",
        )

    def test_3_skeleton_delayed_300ms_and_hidden_at_rest(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertRegex(
            css,
            r"\.htmx-request \.uas-skeleton\.htmx-indicator\{opacity:0;animation:uas-skeleton-appear 0s linear 300ms forwards\}",
        )
        self.assertIn("@keyframes uas-skeleton-appear{to{opacity:1}}", css)
        skeleton = (ROOT / "templates/components/skeleton.html").read_text(encoding="utf-8")
        self.assertIn("htmx-indicator", skeleton)
        self.assertIn("uas-skeleton", skeleton)

    def test_4_spacing_scale_declared_in_tokens(self):
        css = TOKENS.read_text(encoding="utf-8")
        found = dict(re.findall(r"(--space-\d+)\s*:\s*([\d.]+rem)", css))
        expected = {
            "--space-1": ".25rem", "--space-2": ".5rem", "--space-3": ".75rem",
            "--space-4": "1rem", "--space-5": "1.25rem", "--space-6": "1.5rem",
            "--space-7": "2rem", "--space-8": "2.5rem", "--space-9": "3rem",
        }
        for name, value in expected.items():
            self.assertEqual(found.get(name), value, f"رمز المسافة {name} مفقود أو مُغيَّر في tokens.css")

    def test_5_governed_rules_use_only_scale_or_documented_values(self):
        css = APP_CSS.read_text(encoding="utf-8")
        violations = []
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
            selector, body = m.group(1).strip(), m.group(2)
            if not GOVERNED_SELECTORS.search(selector):
                continue
            for declaration in body.split(";"):
                if not re.match(r"\s*(margin|padding|gap|row-gap|column-gap)", declaration):
                    continue
                for token in declaration.split(":")[1].split():
                    if re.fullmatch(r"-?\d*\.?\d+rem", token) and token not in ALLOWED_SPACING:
                        violations.append(f"{selector[:70]} => {declaration.strip()}")
        self.assertFalse(
            violations,
            "قيم مسافات خارج سلّم --space-* وقيم الترحيل الموثقة (§6) في قواعد التخطيط المحكومة:\n" + "\n".join(violations),
        )

    def test_6_end_push_class_uses_logical_property(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertRegex(css, r"\.uas-end\{margin-inline-start:auto\}")

    def test_7_no_physical_direction_properties_in_layout_rules(self):
        css = APP_CSS.read_text(encoding="utf-8")
        violations = []
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
            selector, body = m.group(1).strip(), m.group(2)
            if not GOVERNED_SELECTORS.search(selector):
                continue
            for prop in ("margin-left", "margin-right", "padding-left", "padding-right"):
                if re.search(rf"(?:^|;){re.escape(prop)}", body):
                    violations.append(f"{selector[:70]} => {prop}")
        self.assertFalse(violations, "خصائص اتجاه فيزيائية في قواعد التخطيط (تُفسد RTL/LTR):\n" + "\n".join(violations))
        self.assertIn(".uas-skeleton:dir(rtl) .uas-shimmer{animation-direction:reverse}", css)

    def test_8_export_buttons_pushed_to_inline_end_in_templates(self):
        violations = []
        for p in sorted(TEMPLATES.rglob("*.html")):
            text = p.read_text(encoding="utf-8")
            for line in text.splitlines():
                for label in EXPORT_LABELS:
                    if label in line and "<a" in line and "uas-end" not in line:
                        violations.append(f"{p.relative_to(ROOT)}: {line.strip()[:120]}")
        self.assertFalse(violations, "أزرار التصدير يجب أن تحمل الصنف uas-end (§8):\n" + "\n".join(violations))

    def test_9_export_buttons_inside_actions_container_in_templates(self):
        failures = []
        for p in sorted(TEMPLATES.rglob("*.html")):
            text = p.read_text(encoding="utf-8")
            if not any(label in text for label in EXPORT_LABELS):
                continue
            parser = parse_layout(text)
            for anchor in find_export_anchors(parser):
                if nearest_ancestor_with_class(anchor, "uas-actions") is None:
                    failures.append(f"{p.relative_to(ROOT)}: زر التصدير ليس داخل حاوية uas-actions")
        self.assertFalse(failures, "\n".join(failures))

    def test_10_uas_end_never_outside_flex_context_in_templates(self):
        failures = []
        for p in sorted(TEMPLATES.rglob("*.html")):
            text = p.read_text(encoding="utf-8")
            if "uas-end" not in text:
                continue
            parser = parse_layout(text)
            for node in parser.nodes:
                if "uas-end" in node["classes"] and nearest_ancestor_with_class(node, "uas-actions") is None:
                    failures.append(f"{p.relative_to(ROOT)}: uas-end خارج حاوية uas-actions ({node['tag']})")
        self.assertFalse(failures, "الصنف uas-end مقبول فقط داخل حاوية uas-actions (flex) (§8):\n" + "\n".join(failures))

    def test_11_export_button_after_tabs_in_templates(self):
        failures = []
        for p in sorted(TEMPLATES.rglob("*.html")):
            text = p.read_text(encoding="utf-8")
            if not any(label in text for label in EXPORT_LABELS) or "uas-tabs" not in text:
                continue
            parser = parse_layout(text)
            for anchor in find_export_anchors(parser):
                container = nearest_ancestor_with_class(anchor, "uas-actions")
                if container is not None:
                    assert_export_layout(container, anchor, failures, str(p.relative_to(ROOT)))
        self.assertFalse(failures, "\n".join(failures))

    def test_12_filters_keep_grid_gap_only(self):
        css = APP_CSS.read_text(encoding="utf-8")
        filters_rule = re.search(r"\.uas-filters\{([^}]*)\}", css)
        self.assertIsNotNone(filters_rule)
        self.assertNotIn("margin-block-end", filters_rule.group(1))
        card_rule = re.search(r"\.card \.uas-filters\{([^}]*)\}", css)
        self.assertIsNotNone(card_rule, "فلاتر البطاقات تحتاج الفاصل الداخلي الموثق")
        self.assertEqual(card_rule.group(1), "margin-block-end:var(--space-4)")
        main_rule = re.search(r"\.uas-main\{([^}]*)\}", css)
        self.assertIn("gap:var(--space-5)", main_rule.group(1))


class ExportLayoutBehaviorTests(TestCase):
    """فحوص سلوكية: تصيير الصفحات الفعلية وفحص شجرة HTML الناتجة."""

    PAGES = [
        ("universe:entity_list", "universe"),
        ("planning:plan_list", "planning"),
        ("tasks:my_tasks", "tasks"),
        ("findings:followup_list", "findings"),
        ("auditlog:list", "auditlog"),
        ("periodic_review:list", "review"),
        ("reports:kpi_dashboard", "kpi"),
    ]

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("spacing_guard_admin", is_superuser=True)
        enable_mfa(cls.user)

    def setUp(self):
        self.client.post("/login/", {"username": self.user.username, "password": TEST_PASSWORD})
        self.client.post("/login/totp/", {"code": totp_now(self.user)})

    def _get(self, url, **extra):
        response = self.client.get(url, **extra)
        self.assertEqual(response.status_code, 200, f"{url} أرجعت {response.status_code}")
        return response.content.decode("utf-8")

    def test_pages_rtl_layout_and_no_active_indicators_at_rest(self):
        for url_name, where in self.PAGES:
            with self.subTest(page=where):
                html = self._get(reverse(url_name))
                self.assertIn('dir="rtl"', html)
                self.assertNotIn("htmx-request", html, f"{where}: مؤشرات HTMX نشطة عند السكون (فراغ محتمل)")

    def test_export_anchor_layout_in_rendered_pages(self):
        for url_name, where in self.PAGES:
            with self.subTest(page=where):
                html = self._get(reverse(url_name))
                anchors = find_export_anchors(parse_layout(html))
                if not anchors:
                    continue
                failures = []
                for anchor in anchors:
                    container = nearest_ancestor_with_class(anchor, "uas-actions")
                    assert_export_layout(container, anchor, failures, where)
                self.assertFalse(failures, f"{where}:\n" + "\n".join(failures))

    def test_planning_export_appears_only_with_results(self):
        from apps.planning.models import AnnualPlan

        html = self._get(reverse("planning:plan_list"))
        self.assertEqual(find_export_anchors(parse_layout(html)), [], "زر التصدير ظهر بلا نتائج")
        AnnualPlan.objects.create(year=2030, title_ar="خطة اختبار")
        html = self._get(reverse("planning:plan_list"))
        anchors = find_export_anchors(parse_layout(html))
        self.assertTrue(anchors, "زر التصدير مفقود مع وجود نتائج")
        failures = []
        for anchor in anchors:
            container = nearest_ancestor_with_class(anchor, "uas-actions")
            assert_export_layout(container, anchor, failures, "planning")
        self.assertFalse(failures, "\n".join(failures))

    def test_universe_htmx_partial_keeps_export_and_indicators(self):
        html = self._get(reverse("universe:entity_list"), HTTP_HX_REQUEST="true")
        self.assertIn("uas-skeleton", html, "الهيكل العظمي مفقود في الاستجابة الجزئية")
        self.assertIn("htmx-indicator", html)
        self.assertTrue(find_export_anchors(parse_layout(html)), "زر التصدير مفقود في الاستجابة الجزئية (يفقد ارتباطه بالفلاتر)")

    def test_auditlog_export_href_preserves_querystring(self):
        html = self._get(reverse("auditlog:list") + "?username=spacing_probe")
        match = re.search(r'href="([^"]*)"[^>]*>\s*[^<]*تصدير Excel', html)
        self.assertIsNotNone(match, "رابط تصدير سجل التدقيق غير موجود")
        self.assertIn("username=spacing_probe", match.group(1))

    def test_ltr_pages_keep_layout(self):
        self.client.post("/en/login/", {"username": self.user.username, "password": TEST_PASSWORD})
        self.client.post("/en/login/totp/", {"code": totp_now(self.user)})
        for url_name, where in (("universe:entity_list", "universe"), ("tasks:my_tasks", "tasks")):
            with self.subTest(page=where, direction="ltr"):
                html = self._get(f"/en{reverse(url_name)}")
                self.assertIn('dir="ltr"', html)
                self.assertNotIn("htmx-request", html)
                anchors = find_export_anchors(parse_layout(html))
                if not anchors:
                    continue
                failures = []
                for anchor in anchors:
                    container = nearest_ancestor_with_class(anchor, "uas-actions")
                    assert_export_layout(container, anchor, failures, f"{where}/ltr")
                self.assertFalse(failures, "\n".join(failures))

    def test_empty_state_has_no_unintended_filler(self):
        html = self._get(reverse("universe:entity_list"))
        self.assertIn("uas-empty", html)
        self.assertNotIn("htmx-request", html)
