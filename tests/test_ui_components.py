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


def button_type(tag):
    """نوع الزر المكتوب في وسمه، أو None؛ لا يُحسب data-type."""
    found = re.search(r'\stype="(\w+)"', tag)
    return found and found.group(1)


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
        self.assertIn("--input:#7b8794", root)  # و-08: إطار الحقول بتباين 3:1 (WCAG 1.4.11)

    def test_messages_render_as_toast_and_errors_persist(self):
        base = BASE.read_text(encoding="utf-8")
        self.assertIn('{% include "components/toast.html" with text=message variant=message.tags %}', base)
        self.assertNotIn('<div class="alert alert-{{ message.tags }}"', base)
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn('[data-toast]:not(.alert-error):not(.alert-danger)', js)


class FormsAndAccessibilityTest(TestCase):
    LIST_TEMPLATES = [
        "templates/periodic_review/_review_results.html",
        "templates/auditlog/_log_results.html",
        "templates/engagements/engagement_list.html",
        "templates/notifications/notification_list.html",
        "templates/reports/report_list.html",
        "templates/findings/followup_list.html",
        "templates/universe/_entity_results.html",
        "templates/tasks/_my_results.html",
        "templates/responses/my_findings.html",
        "templates/reports/text_list.html",
    ]

    def test_errorlist_and_as_p_inputs_are_styled(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn("ul.errorlist{", css)
        self.assertIn("form p:has(> ul.errorlist)>input", css)
        self.assertIn("form p>input:not([type=checkbox]):not([type=radio]):not([type=submit])", css)

    def test_sr_only_defined_and_filters_rule_removed(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".sr-only{", css)
        self.assertNotIn(".filters{", css)

    def test_list_templates_use_empty_state_component(self):
        for path in self.LIST_TEMPLATES:
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn('{% include "components/empty_state.html" with text=empty_text', src, path)
            self.assertNotIn('<p>{% translate "لا', src, path)

    def test_list_tables_have_sr_only_caption(self):
        for path in self.LIST_TEMPLATES:
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn('<caption class="sr-only">', src, path)

    def test_no_bare_table_headers(self):
        import glob

        for f in glob.glob(str(ROOT / "templates" / "**" / "*.html"), recursive=True):
            src = Path(f).read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"<th>", src), [], f)

    def test_form_templates_have_top_error_alert(self):
        for path in (
            "templates/universe/entity_form.html",
            "templates/universe/assessment_form.html",
            "templates/planning/plan_form.html",
            "templates/planning/item_form.html",
        ):
            # P4-ج1: تنبيه الأخطاء العلوي صار في هيكل النموذج؛ القالب إما يرثه أو يحمله بنفسه
            src = (ROOT / path).read_text(encoding="utf-8")
            if '{% extends "layouts/form.html" %}' in src:
                archetype = (ROOT / "templates/layouts/form.html").read_text(encoding="utf-8")
                self.assertIn("{% if form.errors %}", archetype, path)
            else:
                self.assertIn("{% if form.errors %}", src, path)

    def test_logos_have_decoding_async(self):
        for path in ("templates/base.html", "templates/base_auth.html", "templates/components/empty_state.html"):
            self.assertIn('decoding="async"', (ROOT / path).read_text(encoding="utf-8"), path)

    def test_migrated_filters_templates_use_filters_tag(self):
        for path in ("templates/universe/entity_list.html", "templates/settings_i18n/settings_page.html"):
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn("{% filters action_url=", src, path)
            self.assertNotIn('class="filters"', src, path)


class ListsAndSortingTest(TestCase):
    """الدفعة الرابعة: ترقيم القوائم، شارات الحالة المتبقية، فرز الأعمدة، وروابط العودة."""

    PAGINATED = (
        "templates/engagements/engagement_list.html",
        "templates/planning/plan_list.html",
        "templates/reports/report_list.html",
        "templates/reports/text_list.html",
        "templates/findings/followup_list.html",
    )

    def test_paginated_lists_loop_page_obj_and_include_pager(self):
        for path in self.PAGINATED:
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn("page_obj.object_list", src, path)
            self.assertIn('include "components/pager.html" with page_obj=page_obj qs=querystring', src, path)

    def test_status_badge_replaces_plain_display(self):
        for path in (
            "templates/engagements/engagement_list.html",
            "templates/tasks/_my_results.html",
            "templates/reports/import_dashboard.html",
            "templates/reports/import_batch.html",
            "templates/planning/plan_detail.html",
            "templates/engagements/work_program.html",
            "templates/findings/finding_detail.html",
        ):
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn("{% status_badge ", src, path)
            self.assertNotIn("{{ task.get_status_display }}", src, path)
            self.assertNotIn("{{ batch.get_state_display }}", src, path)

    def test_engagement_detail_status_badge(self):
        src = (ROOT / "templates/engagements/engagement_detail.html").read_text(encoding="utf-8")
        self.assertIn("{% status_badge engagement.status engagement.get_status_display %}", src)
        self.assertNotIn("engagements:engagement_list", src)  # الرجوع من المصدر الموحّد (tests/ui/test_page_trail.py)

    def test_sort_header_tag_renders_aria_and_preserves_querystring(self):
        from django.template import Context, Template
        from django.test import RequestFactory

        request = RequestFactory().get("/x?tab=overdue&entity=3&page=4&sort=status&dir=asc")
        html = Template('{% load ui %}{% sort_header "status" "الحالة" %}').render(Context({"request": request}))
        self.assertIn('aria-sort="ascending"', html)
        self.assertIn("dir=desc", html)
        self.assertIn("tab=overdue", html)
        self.assertNotIn("page=4", html)

    def test_sort_header_without_request_renders_plain_th(self):
        from django.template import Context, Template

        html = Template('{% load ui %}{% sort_header "created_at" "الطابع الزمني" %}').render(Context())
        self.assertIn('<th scope="col">', html)
        self.assertNotIn("aria-sort", html)

    def test_log_list_uses_sort_headers(self):
        src = (ROOT / "templates/auditlog/_log_results.html").read_text(encoding="utf-8")
        self.assertIn('{% sort_header "created_at"', src)

    def test_followup_list_uses_sort_headers(self):
        src = (ROOT / "templates/findings/followup_list.html").read_text(encoding="utf-8")
        self.assertIn('{% sort_header "due_date"', src)

    def test_sortable_header_link_css(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".uas-tablewrap th a{color:inherit;text-decoration:none}", css)

    def test_status_variants_cover_new_status_families(self):
        from apps.core.templatetags.ui import STATUS_VARIANTS

        for value in (
            "assigned", "blocked", "done",
            "planned", "in_progress", "under_review", "reporting", "completed", "cancelled",
            "issued", "corrected", "previewed", "committed", "rejected",
            "partially_done", "not_done",
        ):
            self.assertIn(value, STATUS_VARIANTS, value)

    def test_pagination_helper_pops_page_and_keeps_filters(self):
        from django.test import RequestFactory

        from apps.core.pagination import paginate

        request = RequestFactory().get("/x?tab=overdue&entity=3&page=4")
        page, querystring = paginate(request, list(range(60)))
        self.assertEqual(querystring, "tab=overdue&entity=3")
        self.assertEqual(page.number, 3)
        self.assertEqual(page.paginator.num_pages, 3)


class ConfirmAndFieldsTest(TestCase):
    FIELD_TEMPLATES = [
        "templates/periodic_review/review_form.html",
        "templates/responses/response_form.html",
        "templates/engagements/engagement_form.html",
        "templates/workpapers/workpaper_form.html",
        "templates/findings/finding_form.html",
        "templates/findings/recommendation_form.html",
        "templates/universe/assessment_form.html",
        "templates/universe/entity_form.html",
        "templates/tasks/task_form.html",
        "templates/planning/item_form.html",
        "templates/planning/plan_form.html",
        "templates/accounts/forgot.html",
        "templates/accounts/force_change.html",
        "templates/accounts/password_change.html",
        "templates/accounts/admin_user_create.html",
        "templates/accounts/_access_editor.html",
        "templates/settings_i18n/_holiday_editor.html",
    ]

    def test_confirm_component_included_once_in_base(self):
        base = BASE.read_text(encoding="utf-8")
        self.assertEqual(base.count('{% include "components/confirm.html" %}'), 1)
        src = render_component("confirm")
        self.assertIn("<dialog", src)
        self.assertIn('class="uas-confirm"', src)
        self.assertIn("data-confirm-ok", src)
        self.assertIn("data-confirm-cancel", src)
        self.assertIn('data-variant="destructive"', src)

    def test_confirm_css_and_js_wiring(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".uas-confirm{", css)
        self.assertIn(".uas-confirm::backdrop{", css)
        self.assertIn(".uas-confirm__actions{", css)
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn('hasAttribute("data-confirm")', js)
        self.assertIn("requestSubmit", js)
        self.assertIn('getElementById("uas-confirm")', js)

    def test_destructive_post_forms_have_confirm(self):
        count = 0
        for f in sorted(ROOT.glob("templates/**/*.html")):
            src = f.read_text(encoding="utf-8")
            if "design_gallery" in str(f):
                continue
            for m in re.finditer(r'<form[^>]*method="post"[^>]*>', src):
                tag = m.group(0)
                if "data-confirm" in tag or "data-hold-confirm" in tag:
                    count += 1
                    end = src.find("</form>", m.end())
                    body = src[m.end():end]
                    if "cancel_form.as_p" not in body and "notifications:read_all" not in tag:
                        if any(name in tag for name in ("reports:report_approve", "reports:report_issue", "reports:correction_approve", "rcm:version_approve", "accounts:admin_user_activate", "correspondence:approve", "correspondence:template_activate")):
                            continue
                        self.assertIn('data-variant="destructive"', body, f)
        self.assertGreaterEqual(count, 17)

    def test_button_type_reads_the_attribute_itself(self):
        self.assertEqual([button_type(b) for b in ('<button type="submit">', '<button class="btn" type="button">', '<button data-type="submit">', "<button>")],
                         ["submit", "button", None, None])

    def test_hold_confirm_forms_have_the_button_the_script_looks_for(self):
        """app.js يبحث عن button[type=submit]؛ زر بلا نوع يرسل بنقرة واحدة بلا تأكيد وبصمت."""
        self.assertIn('var btn = form.querySelector("button[type=submit]");', (ROOT / "static/js/app.js").read_text(encoding="utf-8"))
        count = 0
        for f in sorted(ROOT.glob("templates/**/*.html")):
            src = f.read_text(encoding="utf-8")
            for m in re.finditer(r"<form[^>]*data-hold-confirm[^>]*>", src):
                count += 1
                buttons = re.findall(r"<button[^>]*>", src[m.end():src.find("</form>", m.end())])
                with self.subTest(template=f.name, form=m.group(0)[:90]):
                    self.assertEqual([button_type(b) for b in buttons if button_type(b) != "button"], ["submit"])
        self.assertGreater(count, 0)

    def test_field_tag_renders_label_input_and_errors(self):
        from django import forms

        class Demo(forms.Form):
            name = forms.CharField(label="الاسم")
            hidden = forms.CharField(widget=forms.HiddenInput)

        from django.template import Context, Template

        form = Demo(data={})
        t = Template('{% load ui %}{% field form.name hint="تلميح" %}').render(Context({"form": form}))
        self.assertIn('<div class="field">', t)
        self.assertIn('<label class="label" for="id_name">', t)
        self.assertIn('name="name"', t)
        self.assertIn('class="uas-hint"', t)
        self.assertIn('<ul class="errorlist" id="id_name_error" role="alert">', t)
        self.assertIn("aria-invalid=\"true\"", t)
        self.assertIn('aria-describedby="id_name_hint id_name_error"', t)
        self.assertIn('<span class="uas-required" aria-hidden="true">*</span>', t)
        th = render_to_string("components/field.html", {"field": Demo()["hidden"]})
        self.assertNotIn("aria-describedby", th)
        self.assertNotIn('class="field"', th)
        self.assertIn('type="hidden"', th)

    def test_form_templates_use_field_layer(self):
        for path in self.FIELD_TEMPLATES:
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn("{% field f %}", src, path)
            form_name = "holiday_form" if path.endswith("/_holiday_editor.html") else "form"
            self.assertIn("{{ %s.non_field_errors }}" % form_name, src, path)
            self.assertNotIn("form.as_p", src, path)
        item = (ROOT / "templates/planning/item_form.html").read_text(encoding="utf-8")
        self.assertIn("{% for f in change_form %}{% field f %}{% endfor %}", item)
        # حقل الرمز في الدخول والتفعيل يُعرض بمكوّن OTP المشترك لا بـ{% field f %} (P2-ج)، ويبقى ممنوعاً as_p
        for path in ("templates/accounts/login_totp.html", "templates/accounts/mfa_setup.html"):
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn("components/otp_input.html", src, path)
            self.assertNotIn("form.as_p", src, path)

    def test_legacy_css_layer_removed(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertNotIn(".auth-card", css)
        self.assertNotIn(".btn-danger", css)
        self.assertNotIn(".cards{", css)
        self.assertIsNone(re.search(r"(?<![\w.-])dl\{", css))
        for f in ROOT.glob("templates/**/*.html"):
            src = f.read_text(encoding="utf-8")
            if "design_gallery" in str(f):
                continue
            self.assertNotIn("auth-card", src, f)
            self.assertNotIn("btn-danger", src, f)

    def test_new_identity_classes_used(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".uas-narrow{", css)
        self.assertIn(".uas-dl{", css)
        self.assertIn(".uas-hint{", css)
        accounts = list((ROOT / "templates/accounts").glob("*.html"))
        self.assertGreater(len(accounts), 5)
        for f in accounts:
            src = f.read_text(encoding="utf-8")
            if "auth-card" in src:
                self.assertIn("uas-narrow", src, f)
        for path in ("templates/engagements/engagement_detail.html", "templates/planning/plan_detail.html"):
            self.assertIn('<dl class="uas-dl">', (ROOT / path).read_text(encoding="utf-8"), path)


class FeedbackAndPartialUpdatesTest(TestCase):
    def test_pager_with_hx_target_emits_htmx_attributes(self):
        page = Paginator(list(range(30)), 25).get_page(1)
        html = render_component("pager", page_obj=page, qs="status=assigned", hx_target="#tasks-results")
        self.assertIn('href="?status=assigned&amp;page=2"', html)
        self.assertIn('hx-get="?status=assigned&amp;page=2"', html)
        self.assertIn('hx-target="#tasks-results"', html)
        self.assertIn('hx-swap="innerHTML"', html)
        self.assertIn('hx-push-url="true"', html)
        self.assertIn('hx-indicator="#tasks-results"', html)

    def test_pager_without_hx_target_keeps_plain_links(self):
        page = Paginator(list(range(30)), 25).get_page(1)
        html = render_component("pager", page_obj=page, qs="status=assigned")
        self.assertIn('href="?status=assigned&amp;page=2"', html)
        self.assertNotIn("hx-get", html)
        self.assertNotIn("hx-target", html)

    def test_my_results_includes_pager_for_htmx_target(self):
        src = (ROOT / "templates/tasks/_my_results.html").read_text(encoding="utf-8")
        self.assertIn(
            '{% include "components/pager.html" with page_obj=page_obj qs=qs hx_target="#tasks-results" %}',
            src,
        )

    def test_button_spinner_wiring_in_js_and_css(self):
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn("data-loading", js)
        self.assertIn("multipart/form-data", js)
        self.assertIn("uas-btn-spinner", js)
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".uas-btn-spinner{", css)
        self.assertIn(".btn:disabled{", css)

    def test_long_running_forms_use_field_layer(self):
        converted = {
            "templates/responses/response_detail.html": ("attachment_form",),
            "templates/workpapers/workpaper_detail.html": ("evidence_form",),
            "templates/settings_i18n/settings_page.html": ("form",),
            "templates/settings_i18n/_holiday_editor.html": ("holiday_form",),
        }
        for path, forms in converted.items():
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn("{% field f %}", src, path)
            for form in forms:
                self.assertNotIn("{{ %s.as_p }}" % form, src, path)

    def test_gallery_shows_button_spinner_card(self):
        src = (ROOT / "templates/core/design_gallery.html").read_text(encoding="utf-8")
        self.assertIn("uas-btn-spinner", src)


def _contrast_ratio(bg_hex, fg_hex):
    def linear(channel):
        channel = channel / 255
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    def luminance(hexc):
        hexc = hexc.lstrip("#")
        return (
            0.2126 * linear(int(hexc[0:2], 16))
            + 0.7152 * linear(int(hexc[2:4], 16))
            + 0.0722 * linear(int(hexc[4:6], 16))
        )

    first, second = luminance(bg_hex), luminance(fg_hex)
    lighter, darker = max(first, second), min(first, second)
    return (lighter + 0.05) / (darker + 0.05)


class DarkRiskContrastTest(TestCase):
    LEVELS = ("critical", "high", "medium", "low", "very-low")

    def _tokens(self):
        return TOKENS.read_text(encoding="utf-8")

    def _pairs(self, css_block, prefix):
        pairs = {}
        for level in self.LEVELS:
            key = level.replace("-", "-")
            bg = re.search(rf"--{prefix}-{key}:\s*(#[0-9A-Fa-f]{{6}})", css_block)
            fg = re.search(rf"--{prefix}-{key}-text:\s*(#[0-9A-Fa-f]{{6}})", css_block)
            if bg and fg:
                pairs[level] = (bg.group(1), fg.group(1))
        return pairs

    def test_light_risk_pairs_meet_contrast(self):
        css = self._tokens().split('[data-theme="dark"]', 1)[0]
        pairs = self._pairs(css, "risk")
        self.assertEqual(len(pairs), 5)
        for level, (bg, fg) in pairs.items():
            self.assertGreaterEqual(_contrast_ratio(bg, fg), 4.5, level)

    def test_dark_risk_pairs_meet_contrast(self):
        dark_block = self._tokens().split('[data-theme="dark"]', 1)[1]
        pairs = self._pairs(dark_block, "dark-risk")
        self.assertEqual(len(pairs), 5)
        for level, (bg, fg) in pairs.items():
            self.assertGreaterEqual(_contrast_ratio(bg, fg), 4.5, level)

    def test_dark_block_rebinds_risk_tokens(self):
        dark_block = self._tokens().split('[data-theme="dark"]', 1)[1]
        for level in self.LEVELS:
            self.assertIn(f"--risk-{level}:var(--dark-risk-{level})", dark_block, level)

    def test_dark_risk_values_differ_from_light(self):
        css = self._tokens()
        light_block, dark_block = css.split('[data-theme="dark"]', 1)
        light = self._pairs(light_block, "risk")
        dark = self._pairs(dark_block, "dark-risk")
        for level in self.LEVELS:
            self.assertNotEqual(light[level][0].lower(), dark[level][0].lower(), level)


class MobileCardsAndTreeTest(TestCase):
    def test_cards_css_rules_exist(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".uas-cards td::before{content:attr(data-label)", css)
        self.assertIn(".uas-cards td:not([data-label])::before{content:none}", css)
        self.assertIn(".uas-cards tr:has(>th){display:none}", css)

    def test_my_tasks_and_followup_tables_use_cards(self):
        for path, min_labels in (
            ("templates/tasks/_my_results.html", 5),
            ("templates/findings/followup_list.html", 7),
            ("templates/workpapers/workpaper_detail.html", 5),
            ("templates/responses/response_detail.html", 4),
        ):
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn('class="table uas-cards"', src, path)
            self.assertGreaterEqual(src.count("data-label="), min_labels, path)

    def test_page_level_templates_use_page_header(self):
        converted = (
            "templates/accounts/admin_users.html",
            "templates/accounts/profile.html",
            "templates/auditlog/log_detail.html",
            "templates/auditlog/log_list.html",
            "templates/engagements/engagement_detail.html",
            "templates/engagements/engagement_form.html",
            "templates/engagements/engagement_list.html",
            "templates/engagements/work_program.html",
            "templates/findings/finding_detail.html",
            "templates/findings/finding_form.html",
            "templates/findings/followup_list.html",
            "templates/findings/recommendation_form.html",
            "templates/notifications/notification_list.html",
            "templates/periodic_review/review_form.html",
            "templates/periodic_review/review_list.html",
            "templates/planning/item_form.html",
            "templates/planning/plan_detail.html",
            "templates/planning/plan_form.html",
            "templates/planning/plan_list.html",
            "templates/reports/distribution_password.html",
            "templates/reports/import_batch.html",
            "templates/reports/import_dashboard.html",
            "templates/reports/kpi_dashboard.html",
            "templates/reports/report_detail.html",
            "templates/reports/report_form.html",
            "templates/reports/report_list.html",
            "templates/reports/role_exchange.html",
            "templates/reports/text_list.html",
            "templates/responses/auditee_finding_detail.html",
            "templates/responses/my_findings.html",
            "templates/responses/response_detail.html",
            "templates/responses/response_form.html",
            "templates/settings_i18n/settings_page.html",
            "templates/tasks/my_list.html",
            "templates/tasks/task_form.html",
            "templates/universe/assessment_form.html",
            "templates/universe/entity_detail.html",
            "templates/universe/entity_form.html",
            "templates/universe/entity_list.html",
            "templates/workpapers/workpaper_detail.html",
            "templates/workpapers/workpaper_form.html",
        )
        for path in converted:
            src = (ROOT / path).read_text(encoding="utf-8")
            # الرأس الموحَّد إما بمكوّن page_header أو بوراثة هيكل من layouts/ (P1-د) الذي يملكه
            self.assertTrue("components/page_header.html" in src or '{% extends "layouts/' in src, path)
            self.assertNotIn("<h1>", src, path)

    def test_sort_headers_in_list_templates(self):
        for path, min_sorts in (
            ("templates/auditlog/_log_results.html", 5),
            ("templates/findings/followup_list.html", 2),
            ("templates/engagements/engagement_list.html", 6),
            ("templates/planning/plan_list.html", 5),
            ("templates/reports/report_list.html", 3),
            ("templates/reports/text_list.html", 2),
            ("templates/notifications/notification_list.html", 2),
            ("templates/periodic_review/_review_results.html", 4),
            ("templates/accounts/admin_users.html", 2),
        ):
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertGreaterEqual(src.count("{% sort_header"), min_sorts, path)

    def test_apply_sort_wired_in_views(self):
        for path in (
            "apps/engagements/views.py",
            "apps/planning/views.py",
            "apps/reports/views.py",
            "apps/notifications/views.py",
            "apps/periodic_review/views.py",
            "apps/accounts/views.py",
        ):
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn("apply_sort(", src, path)

    def test_remaining_list_tables_use_cards(self):
        for path, min_tables, min_labels in (
            ("templates/accounts/admin_access_requests.html", 1, 8),
            ("templates/accounts/admin_users.html", 1, 5),
            ("templates/engagements/engagement_list.html", 1, 7),
            ("templates/notifications/notification_list.html", 1, 4),
            ("templates/periodic_review/_review_results.html", 1, 7),
            ("templates/planning/plan_list.html", 1, 5),
            ("templates/reports/report_list.html", 2, 12),
            ("templates/reports/text_list.html", 1, 4),
            ("templates/responses/my_findings.html", 1, 6),
            ("templates/auditlog/_log_results.html", 1, 7),
            ("templates/engagements/work_program.html", 1, 2),
        ):
            src = (ROOT / path).read_text(encoding="utf-8")
            self.assertEqual(src.count('class="table uas-cards"'), min_tables, path)
            self.assertGreaterEqual(src.count("data-label="), min_labels, path)

    def test_entity_tree_uses_data_depth_without_inline_style(self):
        src = (ROOT / "templates/universe/_entity_results.html").read_text(encoding="utf-8")
        self.assertIn('class="table uas-tree"', src)
        self.assertIn('data-depth="{{ depth }}"', src)
        self.assertNotIn("style=", src)
        css = APP_CSS.read_text(encoding="utf-8")
        for depth in range(1, 7):
            self.assertIn(f'[data-depth="{depth}"]{{padding-inline-start:{20 * depth}px}}', css)

    def test_entity_list_includes_pager(self):
        src = (ROOT / "templates/universe/_entity_results.html").read_text(encoding="utf-8")
        self.assertIn('{% include "components/pager.html" with page_obj=page_obj qs=querystring hx_target="#entity-results" %}', src)


class FieldLayerCompletionTest(TestCase):
    ENTRY_FORMS = {
        "templates/findings/finding_detail.html": [
            "{% field review_form.decision %}",
            "{% field review_form.comment %}",
            "{% field recommendation_form.title_ar %}",
            "{% field recommendation_form.title_en %}",
            "{% field recommendation_form.text_ar %}",
            "{% field recommendation_form.text_en %}",
            "{% field round_form.status %}",
            "{% field round_form.progress_notes %}",
            "{% field round_form.target_date %}",
        ],
        "templates/responses/auditee_finding_detail.html": [
            "{% field response_form.stance %}",
            "{% field response_form.objection_justification %}",
            "{% field response_form.processing_plan %}",
            "{% field response_form.target_date %}",
        ],
        "templates/engagements/work_program.html": [
            "{% field procedure_form.sequence %}",
            "{% field procedure_form.description %}",
        ],
    }

    COMMAND_FORMS = {
        "templates/findings/finding_detail.html": [
            "return_form", "send_form", "extend_form", "repeat_form",
            "materiality_form", "tolerance_form",
        ],
        "templates/engagements/engagement_detail.html": [
            "reopen_form", "cancel_form", "member_form", "declaration_form",
            "task_done_form", "task_block_form", "task_reopen_form",
            "task_cancel_form", "wp_review_form", "wp_return_form",
        ],
        "templates/workpapers/workpaper_detail.html": ["review_form", "return_form"],
        "templates/planning/plan_detail.html": ["decision_form"],
        "templates/tasks/_my_results.html": ["task_done_form", "task_block_form"],
    }

    def test_entry_forms_use_field_layer(self):
        for path, expected in self.ENTRY_FORMS.items():
            src = (ROOT / path).read_text(encoding="utf-8")
            for snippet in expected:
                self.assertIn(snippet, src, path)
                old_name = snippet.split("field ")[1].split(".")[0]
                self.assertNotIn("{{ %s.as_p }}" % old_name, src, path)

    def test_command_forms_use_compact_pattern(self):
        for path, names in self.COMMAND_FORMS.items():
            src = (ROOT / path).read_text(encoding="utf-8")
            for name in names:
                self.assertIn(f'<div class="uas-command-form">{{{{ {name}.non_field_errors }}}}{{% for f in {name} %}}{{% field f %}}{{% endfor %}}</div>', src, path)

    def test_command_form_css_rules_exist(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".uas-command-form{", css)
        self.assertIn(".uas-command-form .field{", css)

    def test_gallery_shows_command_form_card(self):
        src = (ROOT / "templates/core/design_gallery.html").read_text(encoding="utf-8")
        self.assertIn("uas-command-form", src)


class PrintAndPreloadTest(TestCase):
    def test_assets_preload_all_tajawal_fonts(self):
        assets = (ROOT / "templates" / "components" / "_assets.html").read_text(encoding="utf-8")
        fonts = [
            "tajawal-arabic-400.woff2",
            "tajawal-arabic-500.woff2",
            "tajawal-arabic-700.woff2",
            "tajawal-latin-400.woff2",
            "tajawal-latin-500.woff2",
            "tajawal-latin-700.woff2",
        ]
        for font in fonts:
            self.assertIn(f'rel="preload" as="font"', assets)
            self.assertIn(font, assets)

    def test_print_media_block_exists(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn("@media print{", css)
        self.assertIn(".uas-nav,.uas-foot", css)
        self.assertIn("break-inside:avoid", css)
        self.assertNotIn(".uas-nav{display:none}", css.split("@media print")[0])


class FooterPlacementTest(TestCase):
    """الفوتر داخل شبكة الصدفة في عمود المحتوى حتى لا يقطع الشريط الجانبي."""

    def test_authenticated_layout_keeps_footer_inside_shell_main_column(self):
        src = BASE.read_text(encoding="utf-8")
        self.assertIn('</main>\n<footer class="uas-foot">', src)
        self.assertIn('</footer>\n</div>', src)
        self.assertNotIn('</main></div>', src)

    def test_footer_grid_column_is_content_column_and_single_column_on_mobile(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".uas-foot{grid-column:2", css)
        mobile_at = css.index("@media(max-width:900px){")
        self.assertGreater(css.index(".uas-foot{grid-column:1}"), mobile_at)


class ButtonHierarchyTest(TestCase):
    """هرمية الأزرار: ثانوي هادئ افتراضيًا داخل صفوف الإجراءات والتبويبات والفلاتر، ورئيسي معلَّم صراحة."""

    def test_default_button_is_quiet_outline_everywhere_without_context_rules(self):
        """Q7 (P1-أ): الثانوي الهادئ هو الافتراضي في كل مكان، فلا حاجة لقواعد سياقية داخل الصفوف والتبويبات والفلاتر."""
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertRegex(css, r"(?m)^\.btn:not\(\[data-variant\]\),\.btn\[data-variant=outline\]\{background:var\(--color-surface\)")
        for context in (".uas-actions", ".uas-tabs", ".uas-filters"):
            self.assertNotIn(f"{context} .btn:not([data-variant])", css)

    def test_buttons_use_radius_scale_not_pill(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(".btn{border-radius:var(--radius-sm)", css)

    def test_list_pages_have_one_header_row_action_and_quiet_secondary(self):
        src = (ROOT / "templates" / "universe" / "entity_list.html").read_text(encoding="utf-8")
        # P4-ب1: القائمة ترث layouts/list.html والإجراء الرئيسي الوحيد في فتحة page_actions (الرأس) لا في صف مستقل
        self.assertIn('{% extends "layouts/list.html" %}', src)
        actions = src[src.index("{% block page_actions %}"):src.index("{% endblock %}", src.index("{% block page_actions %}"))]
        self.assertEqual(actions.count('data-variant="primary"'), 1)
        self.assertNotIn('<div class="uas-actions">', src[src.index("{% block results %}"):])
        self.assertNotIn('uas-actions', (ROOT / "templates" / "universe" / "_entity_results.html").read_text(encoding="utf-8"))

    def test_notifications_tabs_and_bulk_action_share_one_row(self):
        src = (ROOT / "templates" / "notifications" / "notification_list.html").read_text(encoding="utf-8")
        actions_at = src.index('<div class="uas-actions">')
        self.assertLess(actions_at, src.index('uas-tabs'))
        self.assertLess(actions_at, src.index('notifications:read_all'))
        self.assertIn('data-variant="outline" data-size="sm"', src)

    def test_export_buttons_are_not_primary(self):
        for path in (
            "templates/planning/plan_list.html",
            "templates/findings/followup_list.html",
            "templates/tasks/my_list.html",
            "templates/universe/entity_list.html",
            "templates/reports/kpi_dashboard.html",
        ):
            src = (ROOT / path).read_text(encoding="utf-8")
            export_at = src.index("تصدير XLSX")
            btn_start = src.rindex('<a class="btn', 0, export_at)
            self.assertNotIn('data-variant="primary"', src[btn_start:export_at], path)


class AuthFieldIconPaddingTest(TestCase):
    """حشوة أيقونات حقول الدخول يجب أن تتغلب على حشوة طبقة التوافق القديمة حتى لا تتداخل الأيقونة مع النص."""

    def test_icwrap_and_password_padding_outrank_legacy_field_padding(self):
        css = APP_CSS.read_text(encoding="utf-8")
        self.assertIn(
            ".uas-icwrap input:not([type=checkbox]):not([type=radio]){padding-inline-start:2.6rem}",
            css,
        )
        legacy_at = css.index(".field input:not([type=checkbox]):not([type=radio])")
        self.assertGreater(css.index(".uas-icwrap input:not"), legacy_at)

    def test_password_toggle_sits_beside_the_input_not_over_it(self):
        """0.6.4: زر إظهار كلمة المرور بجانب الحقل (صفّ flex) فلا حاجة لحشوة تتغلب على الطبقة القديمة، ولا تراكب ولا هدف لمس صغير."""
        css = APP_CSS.read_text(encoding="utf-8")
        row = next(line for line in css.splitlines() if line.startswith(".uas-pw{"))
        self.assertIn("display:flex", row)
        toggle = next(line for line in css.splitlines() if line.startswith(".uas-pw-toggle{"))
        self.assertNotIn("position:absolute", toggle)
        self.assertNotIn(".uas-pw input:not([type=checkbox]):not([type=radio]){padding-inline-end:2.6rem}", css)
class MainGridOverflowTest(TestCase):
    """عمود المحتوى minmax(0,1fr) حتى لا تفرض الجداول العريضة (سجل التدقيق والأعمال الدورية) تمريرًا أفقيًا للصفحة كلها."""

    def test_main_grid_track_caps_wide_children(self):
        css = APP_CSS.read_text(encoding="utf-8")
        main_rule = next(line for line in css.splitlines() if line.startswith(".uas-main{"))
        self.assertIn("grid-template-columns:minmax(0,1fr)", main_rule)


class SelectTextClippingTest(TestCase):
    """نص الخيار المحدد في القوائم المنسدلة والحقول كان يُقص عموديًا في Chromium على Windows: وراثة line-height:1.6 عبر font:inherit تجعل Chromium يزيح النص للأسفل فيحقنه؛ line-height:normal على الحقول أحادية السطر يعيده كاملًا (textarea متعددة الأسطر تبقى 1.6)."""

    def test_single_line_controls_override_inherited_line_height(self):
        css = APP_CSS.read_text(encoding="utf-8")
        rule = next(
            line
            for line in css.splitlines()
            if line.startswith(".field input:not([type=checkbox]):not([type=radio]):not([type=submit]),.field select")
        )
        self.assertIn("line-height:normal", rule)
        self.assertIn("form p>select", rule)
        self.assertIn(".uas-filters select", rule)
        self.assertNotIn("textarea", rule)
        legacy_at = css.index(".field input:not([type=checkbox]):not([type=radio]),.field select")
        self.assertGreater(css.index(rule), legacy_at)
