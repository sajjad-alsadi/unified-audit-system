"""اختبارات التفاعلات الدقيقة — دفعة 1: السمة ثلاثية الحالة والانتقال والحالة الفارغة.

المرجع: tasks/plan-microinteractions.md وdesign-system/unified-audit-system/MASTER.md.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


class ThemeTriStateTests(SimpleTestCase):
    """01 السمة: فاتح/داكن/تلقائي صريح مع انتقال ألوان 200ms محترم reduced-motion."""

    def test_prepaint_script_distinguishes_explicit_light(self):
        for name in ("templates/base.html", "templates/base_auth.html"):
            src = read(name)
            self.assertIn('t!=="light"', src, f"سكربت ما قبل الرسم في {name} لا يفصل الخيار الفاتح الصريح عن التلقائي")

    def test_toggle_button_declares_three_state_labels(self):
        src = read("templates/base.html")
        for attr in ("data-label-light", "data-label-dark", "data-label-auto"):
            self.assertIn(attr, src, f"زر تبديل السمة يفتقد {attr}")

    def test_auto_state_icon_present_in_sprite(self):
        self.assertIn('id="i-monitor"', read("templates/components/_icons.html"))

    def test_theme_anim_rule_uses_motion_tokens_and_respects_reduced_motion(self):
        css = read("static/css/app.css")
        self.assertIn("uas-theme-anim", css)
        self.assertIn("var(--motion-base)", css)
        rule_start = css.find("uas-theme-anim")
        gate = css.rfind("@media(prefers-reduced-motion:no-preference)", 0, rule_start)
        self.assertGreaterEqual(gate, 0, "انتقال السمة غير محوَّط بـprefers-reduced-motion")

    def test_pdf_templates_stay_light(self):
        pdf_dir = ROOT / "templates_pdf"
        for path in pdf_dir.rglob("*.html"):
            src = path.read_text(encoding="utf-8")
            self.assertNotIn("data-theme", src, f"{path.name} يشير إلى سمة داكنة")
            self.assertNotIn("uas-theme", src, f"{path.name} يقرأ تفضيل السمة")


class EmptyStateTransitionTests(SimpleTestCase):
    """11 انتقال الحالة الفارغة وتمييزها عن «لا نتائج للفلترة»."""

    def test_empty_state_component_supports_filtered_variant(self):
        src = read("templates/components/empty_state.html")
        self.assertIn('variant == "filtered"', src)
        self.assertIn("clear_url", src)
        self.assertIn("مسح الفلاتر", src)

    def test_empty_state_entrance_motion_gated_by_reduced_motion(self):
        css = read("static/css/app.css")
        self.assertIn("uas-empty-in", css)
        rule_start = css.find("uas-empty-in")
        gate = css.rfind("@media(prefers-reduced-motion:no-preference)", 0, rule_start)
        self.assertGreaterEqual(gate, 0, "حركة دخول الحالة الفارغة غير محوَّطة بـprefers-reduced-motion")

    def test_followup_empty_state_uses_filtered_variant_with_clear_link(self):
        src = read("templates/findings/followup_list.html")
        self.assertIn('variant="filtered"', src)
        self.assertIn("clear_url", src)


class ProgressIndicatorTests(SimpleTestCase):
    """02 مؤشرات التقدم: شريط HTMX العلوي، رفع الأدلة، عدّاد المهلة، Stepper، مؤشر PDF."""

    def test_htmx_top_progress_bar_exists_and_uses_layer_token(self):
        self.assertIn('id="uas-progress"', read("templates/base.html"))
        css = read("static/css/app.css")
        self.assertIn("uas-progress__bar", css)
        self.assertIn("var(--z-progress)", css)
        self.assertIn(":dir(rtl)", css, "شريط التقدم لا يعكس اتجاه نموه في RTL")

    def test_progress_bar_shown_after_delay_gate(self):
        js = read("static/js/app.js")
        self.assertIn("htmx:beforeRequest", js)
        self.assertIn("htmx:afterRequest", js)
        self.assertIn("150", js, "شريط التقدم يجب أن يظهر بعد تأخير ~150ms")

    def test_evidence_upload_form_has_progress_attributes(self):
        src = read("templates/workpapers/workpaper_detail.html")
        for attr in ("data-upload-progress", "data-max-bytes", "data-cancel-label", "data-size-error"):
            self.assertIn(attr, src, f"نموذج رفع الدلائل يفتقد {attr}")

    def test_upload_view_passes_max_bytes(self):
        src = read("apps/workpapers/views.py")
        self.assertIn("max_upload_bytes", src)

    def test_workpaper_detail_has_lifecycle_stepper(self):
        src = read("templates/workpapers/workpaper_detail.html")
        self.assertIn("uas-stepper", src)
        self.assertIn('aria-current="step"', src)

    def test_deadline_countdown_elements(self):
        for name in ("templates/responses/auditee_finding_detail.html", "templates/responses/response_detail.html"):
            src = read(name)
            self.assertIn("uas-deadline", src, f"{name} يفتقد عدّاد المهلة")
            self.assertIn("data-deadline", src)

    def test_report_issue_button_shows_loading(self):
        src = read("templates/reports/report_detail.html")
        self.assertIn("data-loading", src)


class SkeletonTransitionTests(SimpleTestCase):
    """03 الهياكل العظمية: أبعاد مطابقة، لمعان RTL، ظهور بعد 300ms، aria-busy، فشل ← إعادة محاولة."""

    def test_skeleton_component_exists_with_variants(self):
        src = read("templates/components/skeleton.html")
        for token in ('variant == "cards"', 'variant == "chart"', "uas-skeleton", "htmx-indicator"):
            self.assertIn(token, src)

    def test_partial_results_include_skeleton(self):
        partials = {
            "templates/tasks/_my_results.html": "table",
            "templates/auditlog/_log_results.html": "table",
            "templates/periodic_review/_review_results.html": "table",
            "templates/universe/_entity_results.html": "table",
        }
        for name, _variant in partials.items():
            src = read(name)
            self.assertIn("components/skeleton.html", src, f"{name} لا يضم هيكلاً عظمياً")

    def test_skeleton_shimmer_respects_rtl_and_delay_and_reduced_motion(self):
        css = read("static/css/app.css")
        self.assertIn("uas-shimmer", css)
        self.assertIn(":dir(rtl)", css)
        self.assertIn("300ms", css, "الهيكل العظمي يجب أن يظهر بعد ~300ms")
        self.assertIn(
            "@media(prefers-reduced-motion:reduce){.htmx-request .uas-skeleton .uas-shimmer{animation:none}}",
            css,
            "لمعان الهيكل العظمي بلا تعطيل reduced-motion",
        )

    def test_aria_busy_and_error_retry_wiring(self):
        js = read("static/js/app.js")
        self.assertIn("aria-busy", js)
        self.assertIn("htmx:responseError", js)
        self.assertIn("htmx.ajax", js, "إعادة المحاولة تستدعي htmx.ajax")

    def test_results_error_strings_rendered_server_side(self):
        src = read("templates/base.html")
        self.assertIn("data-results-error", src)
        self.assertIn("data-results-retry", src)


class InputFeedbackTests(SimpleTestCase):
    """04 تغذية الإدخال: عدّاد أحرف، اهتزاز OTP، قوة كلمة المرور من POL-IS02 الخادمية."""

    def test_password_policy_template_tag_reads_settings(self):
        src = read("apps/core/templatetags/ui.py")
        self.assertIn("password_policy", src)
        self.assertIn("MinimumLengthValidator", src)
        self.assertIn("CharacterClassValidator", src)

    def test_policy_attributes_on_both_bases(self):
        for name in ("templates/base.html", "templates/base_auth.html"):
            src = read(name)
            self.assertIn("data-pw-min", src, f"{name} بلا سياسة كلمة المرور")
            self.assertIn("data-pw-classes", src)

    def test_password_meter_uses_policy_not_hardcoded_heuristic(self):
        js = read("static/js/app.js")
        self.assertIn("data-pw-min", js)
        self.assertIn("uas-pw-checklist", js)
        self.assertNotIn("function score", js, "معيار القوة الصلب القديم ما زال موجوداً")

    def test_char_count_fields_marked(self):
        for name in (
            "templates/findings/finding_form.html",
            "templates/findings/recommendation_form.html",
            "templates/responses/response_form.html",
        ):
            self.assertIn("data-char-count", read(name), f"{name} بلا عدّاد أحرف")

    def test_otp_shake_gated_by_reduced_motion(self):
        css = read("static/css/app.css")
        self.assertIn("uas-otp-shake", css)
        shake = css.find("uas-otp-shake")
        gate = css.rfind("@media(prefers-reduced-motion:no-preference)", 0, shake)
        self.assertGreaterEqual(gate, 0, "اهتزاز OTP غير محوَّط بـprefers-reduced-motion")
