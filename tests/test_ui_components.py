"""
اختبارات مكوّنات الواجهة الجديدة (spinner/toast/pager) وآلية الوضع الداكن.

يفحص: رسم المكوّنات ومعاملاتها، وسلوك pager مع Paginator،
وأن قيم الوضع الفاتح في tokens.css لم تُمس وأن كتلة الوضع الداكن تعيد الربط عبر var() فقط.
"""
import re
from pathlib import Path

from django.core.paginator import Paginator
from django.template.loader import render_to_string
from django.test import TestCase

ROOT = Path(__file__).resolve().parent.parent
TOKENS = ROOT / "static" / "css" / "tokens.css"
APP_CSS = ROOT / "static" / "css" / "app.css"
APP_JS = ROOT / "static" / "js" / "app.js"
BASE = ROOT / "templates" / "base.html"


def render_component(name, **context):
    return render_to_string(f"components/{name}.html", context)


class SpinnerComponentTest(TestCase):
    def test_renders_status_role_and_ring(self):
        html = render_component("spinner")
        self.assertIn('class="uas-spinner"', html)
        self.assertIn('role="status"', html)
        self.assertIn("uas-spinner__ring", html)
        self.assertIn('aria-label=', html)

    def test_renders_optional_text(self):
        html = render_component("spinner", text="تحميل البيانات")
        self.assertIn("تحميل البيانات", html)

    def test_htmx_flag_adds_indicator_class(self):
        self.assertIn("htmx-indicator", render_component("spinner", htmx=1))
        self.assertNotIn("htmx-indicator", render_component("spinner"))


class ToastComponentTest(TestCase):
    def test_renders_polite_status_and_auto_dismiss_hook(self):
        html = render_component("toast", text="تم الحفظ")
        self.assertIn('class="uas-toast alert alert-info"', html)
        self.assertIn('role="status"', html)
        self.assertIn('aria-live="polite"', html)
        self.assertIn("data-toast", html)
        self.assertIn("تم الحفظ", html)

    def test_variant_selects_alert_class(self):
        html = render_component("toast", text="خطأ", variant="error")
        self.assertIn("alert-error", html)


class PagerComponentTest(TestCase):
    def test_hidden_for_single_page(self):
        page = Paginator([1], 10).get_page(1)
        self.assertEqual(render_component("pager", page_obj=page).strip(), "")

    def test_renders_previous_next_and_status(self):
        page = Paginator(list(range(23)), 10).get_page(2)
        html = render_component("pager", page_obj=page)
        self.assertIn('class="uas-pager"', html)
        self.assertIn("page=1", html)
        self.assertIn("page=3", html)
        self.assertIn("uas-pager__status", html)
        self.assertIn("2 / 3", html)

    def test_preserves_querystring(self):
        page = Paginator(list(range(23)), 10).get_page(2)
        html = render_component("pager", page_obj=page, qs="show=open")
        self.assertIn("?show=open&amp;page=1", html)
        self.assertIn("?show=open&amp;page=3", html)


class DarkModeMechanismTest(TestCase):
    def test_dark_block_exists_with_new_variable_names(self):
        css = TOKENS.read_text(encoding="utf-8")
        self.assertIn('[data-theme="dark"]', css)
        self.assertIn("--dark-bg", css)

    def test_light_identity_values_untouched(self):
        css = TOKENS.read_text(encoding="utf-8")
        for token in ("--color-primary:#127d8e", "--risk-critical:#EE0000"):
            self.assertIn(token, css)

    def test_dark_block_remaps_via_var_only(self):
        css = TOKENS.read_text(encoding="utf-8")
        dark_block = css.split('[data-theme="dark"]', 1)[1]
        remaps = re.findall(r"--color-[a-z-]+:\s*([^;]+);", dark_block)
        self.assertTrue(remaps)
        for value in remaps:
            self.assertTrue(
                value.strip().startswith("var("),
                f"قيمة الداكن ليست var(): {value}",
            )

    def test_feedback_classes_are_defined(self):
        css = APP_CSS.read_text(encoding="utf-8")
        for cls in (".uas-spinner", ".uas-toast", ".uas-pager", ".uas-nav__theme"):
            self.assertIn(cls, css)

    def test_theme_toggle_wiring(self):
        self.assertIn('id="theme-toggle"', BASE.read_text(encoding="utf-8"))
        self.assertIn("uas-theme", APP_JS.read_text(encoding="utf-8"))


class FiltersTagTest(TestCase):
    def _render(self, template):
        from django.template import Context, Template

        return Template(template).render(Context({}))

    def test_plain_filters_renders_get_form(self):
        html = self._render('{% load ui %}{% filters action_url="/tasks/" %}<p>X</p>{% endfilters %}')
        self.assertIn('<form method="get" class="uas-filters" action="/tasks/">', html)
        self.assertIn("<p>X</p>", html)
        self.assertNotIn("hx-get", html)

    def test_htmx_attrs_are_emitted(self):
        html = self._render(
            '{% load ui %}{% filters action_url="/tasks/" hx_get="/tasks/" hx_target="#tasks-results" %}X{% endfilters %}'
        )
        self.assertIn('hx-get="/tasks/"', html)
        self.assertIn('hx-target="#tasks-results"', html)
        self.assertIn('hx-trigger="change delay:200ms, submit"', html)
        self.assertIn('hx-swap="innerHTML"', html)
        self.assertIn('hx-push-url="true"', html)
        self.assertIn('hx-indicator="#tasks-results"', html)

    def test_unknown_option_raises(self):
        from django.template import TemplateSyntaxError

        with self.assertRaises(TemplateSyntaxError):
            self._render('{% load ui %}{% filters bogus=1 %}{% endfilters %}')

    def test_hx_target_without_hx_get_raises(self):
        from django.template import TemplateSyntaxError

        with self.assertRaises(TemplateSyntaxError):
            self._render('{% load ui %}{% filters hx_target="#x" %}{% endfilters %}')


class TableAndTokenAdditionsTest(TestCase):
    def test_sticky_and_pin_modifiers_defined(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".uas-tablewrap--sticky", css)
        self.assertIn(".uas-tablewrap--pin", css)
        self.assertIn("max-height:70vh", css)

    def test_kanban_responsive_columns(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn("@media(max-width:900px){.kanban{grid-template-columns:repeat(2,1fr)}}", css)
        self.assertIn(".kanban{grid-template-columns:1fr}", css)

    def test_light_derived_tokens_defined(self):
        css = TOKENS.read_text(encoding="utf-8")
        root = css.split('[data-theme="dark"]', 1)[0]
        self.assertIn("--muted-foreground:#52606d", root)
        self.assertIn("--border:#cbd2d9", root)
        self.assertIn("--input:#cbd2d9", root)

    def test_messages_render_as_toast_and_errors_persist(self):
        base = BASE.read_text(encoding="utf-8")
        self.assertIn('{% include "components/toast.html" with text=message variant=message.tags %}', base)
        self.assertNotIn('<div class="alert alert-{{ message.tags }}"', base)
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn('[data-toast]:not(.alert-error):not(.alert-danger)', js)
