"""حاجز الهياكل الخمسة (P1-د، tasks/plan-ui-archetypes.md): الصفحة تملأ فتحات والهيكل يملك الرأس والإيقاع.

تُعرَض الهياكل هنا بمحتوى اصطناعي (بلا صفحة حقيقية) لتثبيت عقد الفتحات، ثم تُفحص الصفحات المرحَّلة في اختباراتها.
"""
import re
from pathlib import Path

from django.contrib.auth.models import AnonymousUser
from django.template import engines
from django.test import RequestFactory, SimpleTestCase

from tests.ui import lint

ROOT = Path(__file__).resolve().parents[2]
CSS = (ROOT / "static/css/app.css").read_text(encoding="utf-8")
TOKENS = (ROOT / "static/css/tokens.css").read_text(encoding="utf-8")

LAYOUTS = ("list", "detail", "form", "dashboard", "admin")


def render(layout, body=""):
    """يعرض هيكلاً بصفحة اصطناعية تملأ فتحاته؛ `body` فتحات إضافية."""
    source = (
        '{% extends "layouts/' + layout + '.html" %}{% load i18n %}'
        '{% block page_title %}عنوان تجريبي{% endblock %}' + body
    )
    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    return engines["django"].from_string(source).render({}, request)


class ArchetypeLintRuleTests(SimpleTestCase):
    def test_page_extending_base_directly_is_reported(self):
        self.assertEqual(lint.page_without_archetype('{% extends "base.html" %}\n{% block content %}x{% endblock %}'), [1])

    def test_page_extending_an_archetype_is_clean(self):
        for kind in LAYOUTS:
            self.assertEqual(lint.page_without_archetype('{% extends "layouts/' + kind + '.html" %}'), [], kind)

    def test_auth_pages_and_partials_are_not_this_rules_business(self):
        self.assertEqual(lint.page_without_archetype('{% extends "base_auth.html" %}'), [])
        self.assertEqual(lint.page_without_archetype("<tr><td>x</td></tr>"), [])

    def test_load_tag_on_same_line_is_still_detected(self):
        self.assertEqual(lint.page_without_archetype('{% extends "base.html" %}{% load i18n ui %}'), [1])


class ArchetypeContractTests(SimpleTestCase):
    def test_every_layout_renders_one_h1_from_page_title(self):
        for kind in LAYOUTS:
            html = render(kind)
            self.assertEqual(len(re.findall(r"<h1\b", html)), 1, kind)
            self.assertRegex(html, r"<h1[^>]*>\s*عنوان تجريبي\s*</h1>", kind)

    def test_header_slots_are_empty_elements_when_unfilled(self):
        """فتحة فارغة تعني عنصراً فارغاً تماماً ليخفيه CSS بـ:empty (لا مسافة بيضاء داخله)."""
        for kind in LAYOUTS:
            html = render(kind)
            self.assertIn('<p class="uas-head__crumb"></p>', html, kind)
            self.assertIn('<div class="uas-head__actions"></div>', html, kind)

    def test_header_slots_render_their_content(self):
        html = render("list", '{% block page_crumb %}المسار{% endblock %}{% block page_actions %}<a href="#">إجراء</a>{% endblock %}')
        self.assertIn('<p class="uas-head__crumb">المسار</p>', html)
        self.assertRegex(html, r'<div class="uas-head__actions"><a href="#">إجراء</a></div>')

    def test_list_orders_toolbar_before_results(self):
        html = render("list", "{% block toolbar %}TOOLBAR{% endblock %}{% block results %}RESULTS{% endblock %}")
        self.assertLess(html.index("TOOLBAR"), html.index("RESULTS"))

    def test_form_wraps_body_in_a_post_form_with_csrf_and_a_bar(self):
        html = render("form", "{% block form_body %}BODY{% endblock %}{% block form_actions %}BAR{% endblock %}")
        form = re.search(r"<form\b[^>]*>(.*?)</form>", html, re.S)
        self.assertIsNotNone(form, "الهيكل يملك وسم النموذج")
        self.assertIn('method="post"', html)
        self.assertIn("csrfmiddlewaretoken", form.group(1))
        self.assertIn("data-dirty-guard", html)
        self.assertLess(form.group(1).index("BODY"), form.group(1).index("BAR"))
        self.assertRegex(form.group(1), r'<div class="uas-formbar">\s*BAR\s*</div>')

    def test_detail_meta_strip_is_an_empty_element_when_unfilled_and_ordered_before_main(self):
        self.assertIn('<div class="uas-meta"></div>', render("detail"))
        html = render("detail", "{% block page_meta %}META{% endblock %}{% block detail_main %}MAIN{% endblock %}")
        self.assertIn('<div class="uas-meta">META</div>', html)
        self.assertLess(html.index("META"), html.index("MAIN"))

    def test_detail_side_column_is_an_empty_element_when_unfilled(self):
        self.assertIn('<aside class="uas-detail__side"></aside>', render("detail"))

    def test_detail_side_renders_when_filled(self):
        html = render("detail", "{% block detail_main %}MAIN{% endblock %}{% block detail_side %}SIDE{% endblock %}")
        self.assertLess(html.index("MAIN"), html.index("SIDE"))
        self.assertIn('<aside class="uas-detail__side">SIDE</aside>', html)

    def test_admin_has_a_labelled_section_nav_before_the_body(self):
        html = render("admin", "{% block admin_nav %}NAV{% endblock %}{% block admin_body %}BODY{% endblock %}")
        self.assertRegex(html, r'<nav class="uas-admin__nav" aria-label="[^"]+">\s*NAV\s*</nav>')
        self.assertLess(html.index("NAV"), html.index("BODY"))

    def test_dashboard_orders_filters_kpis_panels(self):
        html = render("dashboard", "{% block dashboard_filters %}FILTERS{% endblock %}{% block kpis %}KPIS{% endblock %}{% block panels %}PANELS{% endblock %}")
        self.assertTrue(html.index("FILTERS") < html.index("KPIS") < html.index("PANELS"))


class FormActionsComponentTests(SimpleTestCase):
    def render(self, **ctx):
        t = '{% include "components/form_actions.html" with submit_label=submit_label cancel_url=cancel_url cancel_label=cancel_label %}'
        return engines["django"].from_string(t).render(ctx)

    def test_primary_submit_comes_first_then_outline_cancel(self):
        html = self.render(submit_label="حفظ", cancel_url="/x/", cancel_label="إلغاء")
        self.assertRegex(html, r'type="submit"[^>]*data-variant="primary"|data-variant="primary"[^>]*type="submit"')
        self.assertLess(html.index('data-variant="primary"'), html.index('data-variant="outline"'))
        self.assertIn('href="/x/"', html)

    def test_no_cancel_link_without_url(self):
        html = self.render(submit_label="حفظ", cancel_url="", cancel_label="إلغاء")
        self.assertNotIn("outline", html)


class ArchetypeCssTests(SimpleTestCase):
    def test_empty_header_slots_are_hidden(self):
        rule = re.search(r"\.uas-head :is\(([^)]*)\):empty\{[^}]*display:none", CSS)
        self.assertIsNotNone(rule, "قاعدة إخفاء فتحات الرأس الفارغة")
        for slot in ("uas-head__crumb", "uas-head__sub", "uas-head__actions"):
            self.assertIn("." + slot, rule.group(1))

    def test_form_bar_is_sticky_at_the_bottom(self):
        rule = re.search(r"\.uas-formbar\{([^}]*)\}", CSS)
        self.assertIsNotNone(rule)
        self.assertIn("position:sticky", rule.group(1))
        self.assertIn("inset-block-end", rule.group(1))

    def test_empty_meta_strip_is_hidden(self):
        self.assertRegex(CSS, r"\.uas-meta:empty\{[^}]*display:none")

    def test_detail_side_column_only_when_filled(self):
        self.assertRegex(CSS, r"\.uas-detail__side:empty[^{]*\{[^}]*display:none")

    def test_widths_come_from_tokens(self):
        for token in ("--aside-w", "--nav-w"):
            self.assertIn(token + ":", TOKENS)
            self.assertIn("var(" + token + ")", CSS)


class ArchetypeBodyLayoutTests(SimpleTestCase):
    """زر مباشر في متن الهيكل لا يمتد بعرض الصفحة (ملاحظة المالك: الخلايا والأزرار الممتدة عرضياً)."""

    def test_direct_buttons_in_the_body_do_not_stretch(self):
        rule = re.search(r"([^{}\n]*\.btn)\{justify-self:start\}", CSS)
        self.assertIsNotNone(rule, "قاعدة justify-self:start للأزرار المباشرة")
        for container in (".uas-main", ".uas-detail__main", ".uas-admin__body", ".uas-form"):
            self.assertIn(container + ">.btn", rule.group(1).replace(" ", ""), container)

    def test_detail_columns_are_bounded_tracks_so_wide_controls_cannot_overflow_the_page(self):
        """عمودا التفاصيل شبكتان؛ مسارهما الضمني `auto` يتّسع لأوسع عنصر (قائمة `select` بخيار طويل) فيفيض الصفحة على الجوال.

        كشفته المصفوفة G4 (`page_overflow_x` في «الملاحظة» على الجوال بالعربية) حين نُقلت الصفحة إلى هيكل التفاصيل (P4-د2-ب):
        المتن في `.uas-main` كان مساره `minmax(0,1fr)` فيقصّ `select{max-width:100%}`، وفي `.uas-detail__main` لا مسار صريح.
        """
        rule = re.search(r"\.uas-detail__main,\.uas-detail__side\{([^}]*)\}", CSS)
        self.assertIsNotNone(rule, "قاعدة عمودي التفاصيل")
        self.assertIn("grid-template-columns:minmax(0,1fr)", rule.group(1).replace(" ", ""))

    def test_admin_page_is_one_centered_column_shell(self):
        """رأس الإدارة وقائمتها ومتنها في غلاف واحد مركزي (ملاحظة المالك: توسيط وتناسق)."""
        rule = re.search(r"\.uas-admin-shell\{([^}]*)\}", CSS)
        self.assertIsNotNone(rule)
        self.assertIn("margin-inline:auto", rule.group(1))
        self.assertIn("max-width:calc(var(--field-w)", rule.group(1))
        self.assertRegex(CSS, r"@media\(min-width:64rem\)\{\.uas-admin-shell\{max-width:calc\(var\(--nav-w\)")

    def test_admin_shell_wraps_head_and_grid_in_the_layout(self):
        html = render("admin")
        shell = re.search(r'<div class="uas-admin-shell">(.*)</div>\s*$', html.split("</main>")[0], re.S)
        self.assertIsNotNone(shell)
        self.assertLess(shell.group(1).index("uas-head"), shell.group(1).index("uas-admin__nav"))

    def test_admin_body_has_no_nested_filter_box(self):
        self.assertRegex(CSS, r"\.uas-admin__body \.uas-filters\{[^}]*border:0")


class SettingsPageStructureTests(SimpleTestCase):
    """بطاقات الإعدادات قياسية: رأس + متن لكل بطاقة، ولا عنوان فرعي داخل بطاقة (حشو موحَّد)."""

    SRC = (ROOT / "templates/settings_i18n/settings_page.html").read_text(encoding="utf-8").replace(
        '{% include "settings_i18n/_holiday_editor.html" %}',
        (ROOT / "templates/settings_i18n/_holiday_editor.html").read_text(encoding="utf-8"),
    )

    def test_every_card_has_a_header_and_a_section(self):
        cards = re.findall(r'<div class="card"[^>]*>\s*(.*?)\n</div>', self.SRC, re.S)
        self.assertGreaterEqual(len(cards), 4)
        for body in cards:
            self.assertRegex(body, r"^<header><h2>.*?</h2></header>\s*<section>", body[:60])

    def test_no_subheading_inside_a_card(self):
        self.assertNotIn("<h3>", self.SRC)


class AdminStickyOffsetTests(SimpleTestCase):
    """قائمة الأقسام اللاصقة ومراسيها تحسب ارتفاع الشريط العلوي اللاصق وإلا حُجب أول رابط خلفه (ملاحظة مراجعة الـPR على `8288ae3`)."""

    def test_topbar_height_is_a_token_used_by_the_topbar(self):
        self.assertIn("--topbar-h:", TOKENS)
        self.assertRegex(CSS, r"\.uas-topbar\{[^}]*height:var\(--topbar-h\)")

    def test_sticky_nav_is_offset_below_the_topbar(self):
        rule = re.search(r"\.uas-admin__nav\{position:sticky;inset-block-start:([^}]*)\}", CSS)
        self.assertIsNotNone(rule)
        self.assertIn("var(--topbar-h)", rule.group(1))
        self.assertIn("var(--space-5)", rule.group(1))

    def test_section_anchors_scroll_below_the_topbar(self):
        rule = re.search(r"\.uas-admin__body>\[id\]\{scroll-margin-block-start:([^}]*)\}", CSS)
        self.assertIsNotNone(rule)
        self.assertIn("var(--topbar-h)", rule.group(1))
