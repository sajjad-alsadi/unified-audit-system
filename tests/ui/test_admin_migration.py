"""ترحيل صفحات الإدارة وما جاورها إلى الهياكل (P4-هـ، tasks/plan-ui-page-migration.md §2).

الجداول العريضة (المستخدمون، الطلبات، الأدوار، الصحة) في `layouts/list.html` لأن غلاف `layouts/admin.html` بعرض الحقل
(`--field-w`) فلا يتسع لجدول من ست خانات فأكثر؛ والملف الشخصي (أقسام قصيرة) في `layouts/admin.html` كصفحة الإعدادات.
**نماذج الإجراءات وبواباتها حرفية**: الترحيل عرض لا صلاحيات. صفحتا 403/404 مستثناتان عمداً من الهياكل
(`ARCHETYPE_EXEMPT` في `tests/ui/test_template_lint.py`: «صفحات الأخطاء بلا هيكل عمداً») فلا تدخلان هنا.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2] / "templates"

# القالب ← (الهيكل، الفتحة الرئيسية، ما يجب أن يبقى فيه حرفياً)
PAGES = {
    "accounts/admin_users.html": ("list", "results", [
        "accounts:admin_user_create", "accounts:admin_access_requests", "accounts:admin_roles",
        "accounts:admin_user_unlock", "accounts:admin_user_mfa_reset", "accounts:admin_user_deactivate",
        "accounts:admin_user_activate", "accounts:admin_user_head_title", "data-hold-confirm", "data-confirm", "{% csrf_token %}",
        'name="reason" required maxlength="500"', "sort_header",
    ]),
    "accounts/admin_roles.html": ("list", "results", ["row.cells", "cell.granted"]),
    "accounts/admin_access_requests.html": ("list", "results", [
        "accounts:admin_access_request_decide", "accounts:admin_access_request_execute", 'name="decision"',
        "{% csrf_token %}", "{% field f %}", "requested_by_id == request.user.id", "approved_by_id != request.user.id",
    ]),
    "ops/health.html": ("list", "results", ["components", "row.stale"]),
    "core/search_results.html": ("list", "results", ['action="{% url \'core:search\' %}"', 'name="q"', "group.kind"]),
    "accounts/profile.html": ("admin", "admin_body", [
        "notifications:preferences", "accounts:password_change", "accounts:mfa_recovery_codes",
        "particles-toggle", "'security_alert'", "{% csrf_token %}",
    ]),
}


class AdminMigrationTests(SimpleTestCase):
    def text(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_every_page_extends_its_archetype(self):
        for rel, (layout, _slot, _needles) in PAGES.items():
            with self.subTest(template=rel):
                self.assertRegex(self.text(rel), rf'\{{%\s*extends\s+"layouts/{layout}\.html"\s*%\}}')

    def test_title_comes_from_the_archetype_slot_not_a_raw_h1_or_header_include(self):
        for rel, (_layout, slot, _needles) in PAGES.items():
            with self.subTest(template=rel):
                text = self.text(rel)
                self.assertIn("{% block page_title %}", text)
                self.assertIn("{% block " + slot + " %}", text)
                for forbidden in ("<h1", "components/page_header.html", "{% block content %}"):
                    self.assertNotIn(forbidden, text, forbidden)

    def test_nothing_is_rendered_outside_a_block(self):
        for rel in PAGES:
            with self.subTest(template=rel):
                stripped = re.sub(r"\{%\s*block\s+(\w+)\s*%\}.*?\{%\s*endblock(?:\s+\w+)?\s*%\}", "", self.text(rel), flags=re.S)
                stripped = re.sub(r"\{%\s*(extends|load)\b[^%]*%\}|\{#.*?#\}", "", stripped, flags=re.S)
                self.assertEqual(stripped.strip(), "", f"محتوى خارج الفتحات: {stripped.strip()[:80]}")

    def test_action_forms_and_their_gates_are_preserved_verbatim(self):
        for rel, (_layout, _slot, needles) in PAGES.items():
            with self.subTest(template=rel):
                text = self.text(rel)
                if rel == "accounts/admin_access_requests.html":
                    include = '{% include "accounts/_access_editor.html" %}'
                    self.assertIn(include, text)
                    text = text.replace(include, self.text("accounts/_access_editor.html"))
                for needle in needles:
                    self.assertIn(needle, text, needle)
                posts = len(re.findall(r'<form[^>]*method="post"', text))
                self.assertEqual(text.count("{% csrf_token %}"), posts, "نموذج POST بلا csrf")

    def test_profile_nav_reuses_existing_labels_and_anchors_its_sections(self):
        """قائمة الملف الشخصي مراسٍ لقسميه وروابط الأمان نفسها؛ لا نص جديد ولا قسم بلا مرساة."""
        text = self.text("accounts/profile.html")
        nav = re.search(r"\{% block admin_nav %\}(.*?)\{% endblock %\}", text, re.S).group(1)
        for target in ("accounts:password_change", "accounts:mfa_recovery_codes"):
            self.assertIn(target, nav)
        for anchor in re.findall(r'href="#([\w-]+)"', nav):
            self.assertRegex(text, rf'id="{anchor}"', f"مرساة بلا قسم: {anchor}")

    def test_error_pages_stay_exempt_from_the_archetypes(self):
        for rel in ("core/403.html", "core/404.html"):
            with self.subTest(template=rel):
                self.assertRegex(self.text(rel), r'\{%\s*extends\s+"base\.html"\s*%\}')
