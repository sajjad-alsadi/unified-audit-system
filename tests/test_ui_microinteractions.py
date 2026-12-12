"""اختبارات التفاعلات الدقيقة — دفعة 1: السمة ثلاثية الحالة والانتقال والحالة الفارغة.

المرجع: tasks/plan-microinteractions.md وdesign-system/unified-audit-system/MASTER.md.
"""
import re
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import Client, SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record as real_record
from apps.engagements.models import Engagement, EngagementMember, EngagementStatus, next_sequence
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.tasks.models import Status, Task
from apps.universe.models import AuditableEntity

from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})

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


class HoldToConfirmTests(SimpleTestCase):
    """07 الضغط المطوّل للإجراءات غير القابلة للتراجع + نافذة التأكيد الموسّطة."""

    def test_irreversible_forms_use_hold_confirm(self):
        for name in (
            "templates/workpapers/workpaper_detail.html",
            "templates/findings/finding_detail.html",
            "templates/reports/report_detail.html",
            "templates/accounts/admin_users.html",
        ):
            self.assertIn("data-hold-confirm", read(name), f"{name} يفتقد الضغط المطوّل")

    def test_hold_logic_in_js(self):
        js = read("static/js/app.js")
        self.assertIn("data-hold-confirm", js)
        self.assertIn("1200", js, "مدة الضغط المطوّل 1.2 ثانية")
        self.assertIn("pointerup", js)
        self.assertIn("Escape", js, "زر إلغاء/هروب بلوحة المفاتيح")

    def test_confirm_dialog_centered_enlarged_blurred(self):
        css = read("static/css/app.css")
        self.assertIn(".uas-confirm{position:fixed;inset:0;margin:auto;height:fit-content", css)
        self.assertIn("max-width:min(90vw,30rem)", css)
        self.assertIn("backdrop-filter:blur", css)

    def test_dialog_entrance_gated(self):
        css = read("static/css/app.css")
        self.assertIn("uas-dialog-in", css)


class ParticleFeedbackTests(SimpleTestCase):
    """09 جسيمات الإنجاز: لحظات فعلية فقط، تعطيل كلي اختياري، بديل هادئ تحت reduced-motion."""

    def test_completion_views_tag_celebrate(self):
        for name, token in (
            ("apps/tasks/views.py", "أُنجزت المهمة الفرعية"),
            ("apps/reports/views.py", "اعتُمد التقرير"),
            ("apps/responses/views.py", "أُبقيت الملاحظة"),
            ("apps/workpapers/views.py", "اعتُمدت ورقة العمل"),
        ):
            lines = read(name).splitlines()
            idx = next((i for i, ln in enumerate(lines) if token in ln), -1)
            self.assertGreaterEqual(idx, 0, f"{name}: رسالة الإنجاز غير موجودة")
            window = lines[max(0, idx - 2):idx + 3]
            self.assertTrue(any("celebrate" in ln for ln in window), f"{name}: رسالة الإنجاز بلا وسم celebrate")

    def test_particles_js_and_opt_out(self):
        js = read("static/js/app.js")
        self.assertIn("celebrate", js)
        self.assertIn("uas-particles", js, "تفضيل تعطيل الجسيمات محلياً")

    def test_particles_gated_by_reduced_motion(self):
        js = read("static/js/app.js")
        idx = js.find("function celebrate")
        gate = js.rfind("reduceMotion", 0, idx)
        self.assertGreaterEqual(gate, 0, "الجسيمات لا تحترم reduced-motion")

    def test_extra_tags_reaches_messages_not_gettext(self):
        pattern = re.compile(r'_\(\s*"[^"]*",\s*extra_tags')
        for name in ("apps/reports/views.py", "apps/tasks/views.py", "apps/workpapers/views.py", "apps/responses/views.py"):
            self.assertIsNone(pattern.search(read(name)), f"{name}: extra_tags داخل gettext يكسر الرد وقت التشغيل")

    def test_particles_toggle_on_profile(self):
        self.assertIn("particles-toggle", read("templates/accounts/profile.html"))


class FloatingToolbarTests(SimpleTestCase):
    """08 الشريط العائم + 10 تكديس التحديد: ظهور عند التحديد، عدّار مباشر، Esc، حد 100."""

    def test_my_tasks_has_bulk_toolbar_and_checkboxes(self):
        src = read("templates/tasks/_my_results.html")
        for token in (
            "data-bulk-toolbar",
            "tasks:task_bulk_start",
            'name="ids"',
            "data-bulk-all",
            "data-bulk-count",
            "data-bulk-clear",
        ):
            self.assertIn(token, src, f"قائمة مهامي يفتقد {token}")

    def test_engagement_detail_has_bulk_assign_toolbar(self):
        src = read("templates/engagements/engagement_detail.html")
        for token in (
            "data-bulk-toolbar",
            "tasks:task_bulk_assign",
            'name="assignee"',
            'name="ids"',
            "data-bulk-all",
        ):
            self.assertIn(token, src, f"صفحة مهمة التدقيق تفتقد {token}")

    def test_toolbar_css_uses_z_ladder_and_logical_centering(self):
        css = read("static/css/app.css")
        self.assertIn("var(--z-toolbar)", css, "الشريط العائم خارج سلّم z-index")
        self.assertIn("inset-inline", css, "تمركز الشريط غير منطقي (غير آمن RTL)")

    def test_selection_js_supports_shift_range_escape_and_stagger(self):
        js = read("static/js/app.js")
        for token in ("shiftKey", "Escape", "data-bulk-count", "data-bulk-clear", "uas-chip"):
            self.assertIn(token, js, f"وحدة التحديد تفتقد {token}")
        self.assertIn("aria-live", read("templates/tasks/_my_results.html"), "العدّاد بلا aria-live")

    def test_body_offset_class_prevents_toolbar_overlapping_content(self):
        css = read("static/css/app.css")
        self.assertIn("uas-has-toolbar", css, "لا هامش سفلي ديناميكي عند ظهور الشريط")

    def test_bulk_views_enforce_limit_and_routes_exist(self):
        views = read("apps/tasks/views.py")
        self.assertIn("BULK_LIMIT", views, "حد التحديد الجماعي غير معرَّف")
        urls = read("apps/tasks/urls.py")
        self.assertIn("task_bulk_start", urls)
        self.assertIn("task_bulk_assign", urls)


class BulkActionsViewTests(BaseUserTestCase):
    """نقاط النهاية الجماعية: صلاحيات الأدوار، سجل تدقيق لكل عنصر، حد 100، CSRF."""

    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.auditor2 = make_user("auditor2", "auditor")
        self.outsider = make_user("watcher", "viewer")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            planned_hours=120,
            created_by=self.head,
            updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة تدقيق حوكمة تقنية المعلومات",
            linked_entity=self.entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor2)
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        self.my_tasks = [
            Task.objects.create(
                engagement=self.engagement,
                title_ar=f"مهمة {index}",
                assignee=self.auditor,
                assigned_by=self.supervisor,
                due_date=timezone.localdate() + timedelta(days=7),
            )
            for index in range(1, 4)
        ]
        self.other_tasks = [
            Task.objects.create(
                engagement=self.engagement,
                title_ar=f"مهمة زميل {index}",
                assignee=self.auditor2,
                assigned_by=self.supervisor,
                due_date=timezone.localdate() + timedelta(days=7),
            )
            for index in range(1, 3)
        ]
        _login(self.client, "auditor1")

    def _start_url(self):
        return reverse("tasks:task_bulk_start")

    def _assign_url(self):
        return reverse("tasks:task_bulk_assign")

    def test_bulk_start_transitions_only_own_eligible_tasks(self):
        response = self.client.post(self._start_url(), {"ids": [str(task.pk) for task in self.my_tasks]})
        self.assertEqual(response.status_code, 302)
        for task in self.my_tasks:
            task.refresh_from_db()
            self.assertEqual(task.status, Status.IN_PROGRESS, f"المهمة {task.pk} لم تنتقل")
        for task in self.other_tasks:
            task.refresh_from_db()
            self.assertEqual(task.status, Status.ASSIGNED, "مهمة زميل انتقلت بلا حق")

    def test_bulk_start_records_audit_event_per_item(self):
        before = AuditEvent.objects.filter(event_code="task_status_changed").count()
        self.client.post(self._start_url(), {"ids": [str(task.pk) for task in self.my_tasks]})
        after = AuditEvent.objects.filter(event_code="task_status_changed").count()
        self.assertEqual(after - before, len(self.my_tasks), "سجل التدقيق ليس عنصراً عنصراً")

    def test_bulk_start_ignores_tasks_owned_by_others(self):
        ids = [str(task.pk) for task in self.my_tasks + self.other_tasks]
        response = self.client.post(self._start_url(), {"ids": ids})
        self.assertEqual(response.status_code, 302)
        for task in self.other_tasks:
            task.refresh_from_db()
            self.assertEqual(task.status, Status.ASSIGNED)

    def test_bulk_start_rejects_more_than_limit(self):
        ids = [str(task.pk) for task in Task.objects.all()] + ["11111111-1111-1111-1111-111111111111"] * 100
        response = self.client.post(self._start_url(), {"ids": ids})
        self.assertEqual(response.status_code, 302)
        for task in self.my_tasks:
            task.refresh_from_db()
            self.assertEqual(task.status, Status.ASSIGNED, "تجاوز الحد لم يُرفض")

    def test_bulk_start_requires_permission(self):
        _login(self.client, "watcher")
        response = self.client.post(self._start_url(), {"ids": [str(self.my_tasks[0].pk)]})
        self.assertEqual(response.status_code, 403)

    def test_bulk_start_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        _login(client, "auditor1")
        response = client.post(self._start_url(), {"ids": [str(self.my_tasks[0].pk)]})
        self.assertEqual(response.status_code, 403)

    def test_bulk_assign_moves_selected_tasks_to_member(self):
        _login(self.client, "planner")
        response = self.client.post(
            self._assign_url(),
            {"ids": [str(task.pk) for task in self.my_tasks], "assignee": str(self.auditor2.pk)},
        )
        self.assertEqual(response.status_code, 302)
        for task in self.my_tasks:
            task.refresh_from_db()
            self.assertEqual(task.assignee, self.auditor2, "الإسناد الجماعي لم يُطبَّق")

    def test_bulk_assign_records_audit_event_per_item(self):
        _login(self.client, "planner")
        before = AuditEvent.objects.filter(event_code="task_updated").count()
        self.client.post(
            self._assign_url(),
            {"ids": [str(task.pk) for task in self.my_tasks], "assignee": str(self.auditor2.pk)},
        )
        after = AuditEvent.objects.filter(event_code="task_updated").count()
        self.assertEqual(after - before, len(self.my_tasks))

    def test_bulk_assign_rejects_non_member_assignee(self):
        _login(self.client, "planner")
        self.client.post(
            self._assign_url(),
            {"ids": [str(task.pk) for task in self.my_tasks], "assignee": str(self.outsider.pk)},
        )
        for task in self.my_tasks:
            task.refresh_from_db()
            self.assertEqual(task.assignee, self.auditor, "أُسندت مهمة لغير عضو الفريق")

    def test_bulk_assign_requires_assign_permission(self):
        response = self.client.post(
            self._assign_url(),
            {"ids": [str(task.pk) for task in self.my_tasks], "assignee": str(self.auditor2.pk)},
        )
        self.assertEqual(response.status_code, 403)


class ElasticOverscrollTests(SimpleTestCase):
    """05 الارتداد المرن: مقيَّد باللوحات الطويلة والنوافذ، لمس فقط، وoverscroll-behavior يمنع تسرّب التمرير."""

    def test_overscroll_contained_on_sticky_panels_and_dialog(self):
        css = read("static/css/app.css")
        idx = css.find("overscroll-behavior:contain")
        self.assertGreaterEqual(idx, 0, "لا قاعدة overscroll-behavior:contain")
        rule = css[max(0, css.rfind("}", 0, idx) + 1):idx + 60]
        for token in (".uas-tablewrap--sticky", ".uas-confirm"):
            self.assertIn(token, rule, f"{token} خارج قاعدة منع تسرّب التمرير")

    def test_elastic_bounce_is_touch_only_and_respects_reduced_motion(self):
        js = read("static/js/app.js")
        idx = js.find("uas-elastic")
        self.assertGreaterEqual(idx, 0, "وحدة الارتداد المرن غير موجودة")
        head = js[max(0, idx - 3000):idx]
        self.assertIn("pointer: coarse", head, "الارتداد المرن لا يُقيَّد بأجهزة اللمس")
        self.assertIn("reduceMotion", head, "الارتداد المرن لا يحترم reduced-motion")


class SwipeActionsTests(SimpleTestCase):
    """06 السحب على الصفوف: لمس فقط، عتبة حركة، اتجاه RTL، والبدائل النقرية/اللوحية باقية ظاهرة."""

    def test_rows_marked_for_swipe_in_task_and_finding_lists(self):
        self.assertIn("data-swipe", read("templates/tasks/_my_results.html"), "صفوف مهامي بلا data-swipe")
        self.assertIn("data-swipe", read("templates/findings/followup_list.html"), "صفوف المتابعة بلا data-swipe")

    def test_swipe_js_has_threshold_touch_gate_and_rtl_direction(self):
        js = read("static/js/app.js")
        idx_threshold = js.find("SWIPE_THRESHOLD")
        idx_gate = js.rfind('matchMedia("(pointer: coarse)")', 0, idx_threshold)
        self.assertGreaterEqual(idx_gate, 0, "السحب لا يُقيَّد بأجهزة اللمس")
        section = js[idx_gate:idx_threshold + 4500]
        self.assertIn("SWIPE_THRESHOLD", section, "لا عتبة حركة قبل بدء السحب")
        self.assertIn("rtl", section, "اتجاه السحب لا يعالج RTL")
        self.assertIn("input,button,a,select,textarea", section, "السحب يتداخل مع عناصر التفاعل")

    def test_swipe_css_gives_affordance_and_pans_vertically(self):
        css = read("static/css/app.css")
        self.assertIn("touch-action:pan-y", css, "صفوف السحب تحجز الحركة الأفقية عن المتصفح")
        self.assertIn("data-swipe", css, "لا أثر بصري لإمكانية السحب")


class BulkActionsHardeningTests(BulkActionsViewTests):
    """ملاحظات المراجعة: تحقق UUID، إزالة التكرار، رفض التعارض بين مهمات التدقيق، وضوابط الحماية."""

    def test_bulk_start_rejects_invalid_uuid_without_500(self):
        response = self.client.post(self._start_url(), {"ids": ["not-a-uuid", str(self.my_tasks[0].pk)]})
        self.assertEqual(response.status_code, 302)
        self.assertTemplateNotUsed(response, "500.html")
        for task in self.my_tasks:
            task.refresh_from_db()
            self.assertEqual(task.status, Status.ASSIGNED, "معرف غير صالح عبر جزءاً من الطلب")

    def test_bulk_start_deduplicates_ids(self):
        before = AuditEvent.objects.filter(event_code="task_status_changed").count()
        pk = str(self.my_tasks[0].pk)
        response = self.client.post(self._start_url(), {"ids": [pk, pk, pk]})
        self.assertEqual(response.status_code, 302)
        after = AuditEvent.objects.filter(event_code="task_status_changed").count()
        self.assertEqual(after - before, 1, "المعرف المكرر نُفِّذ أكثر من مرة")

    def test_bulk_assign_rejects_cross_engagement_selection(self):
        entity2 = AuditableEntity.objects.create(name_ar="شعبة أخرى", entity_type="department")
        plan2 = AnnualPlan.objects.create(year=2027, title_ar="خطة ثانية", created_by=self.head)
        item2 = PlanItem.objects.create(
            annual_plan=plan2,
            sequence=1,
            activity_name="تدقيق ثانٍ",
            quarter="q3",
            linked_entity=entity2,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            planned_hours=80,
            created_by=self.head,
            updated_by=self.head,
        )
        engagement2 = Engagement.objects.create(
            engagement_year=2027,
            sequence=next_sequence(2027),
            quarter="q3",
            plan_item=item2,
            division="financial_audit",
            title_ar="مهمة تدقيق ثانية",
            linked_entity=entity2,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=80,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=engagement2, user=self.auditor2)
        foreign_task = Task.objects.create(
            engagement=engagement2,
            title_ar="مهمة في مهمة تدقيق أخرى",
            assignee=self.auditor2,
            assigned_by=self.supervisor,
            due_date=timezone.localdate() + timedelta(days=7),
        )
        _login(self.client, "planner")
        before = AuditEvent.objects.filter(event_code="task_updated").count()
        response = self.client.post(
            self._assign_url(),
            {
                "ids": [str(self.my_tasks[0].pk), str(foreign_task.pk)],
                "assignee": str(self.auditor2.pk),
            },
        )
        self.assertEqual(response.status_code, 302)
        after = AuditEvent.objects.filter(event_code="task_updated").count()
        self.assertEqual(after - before, 0, "تعارض مهمات التدقيق نُفِّذ جزئياً")
        foreign_task.refresh_from_db()
        self.my_tasks[0].refresh_from_db()
        self.assertEqual(foreign_task.assignee, self.auditor2, "المهمة الأجنبية تغيرت")
        self.assertEqual(self.my_tasks[0].assignee, self.auditor, "المهمة المحلية تغيرت")

    def test_bulk_assign_rejects_terminal_engagement(self):
        self.engagement.status = EngagementStatus.CANCELLED
        self.engagement.cancelled_reason = "إلغاء إداري لاختبار الضوابط"
        self.engagement.save()
        _login(self.client, "planner")
        response = self.client.post(
            self._assign_url(),
            {"ids": [str(task.pk) for task in self.my_tasks], "assignee": str(self.auditor2.pk)},
        )
        self.assertEqual(response.status_code, 302)
        for task in self.my_tasks:
            task.refresh_from_db()
            self.assertEqual(task.assignee, self.auditor, "أُسندت مهام على مهمة تدقيق مغلقة")

    def test_bulk_endpoints_reject_get_requests(self):
        self.assertEqual(self.client.get(self._start_url()).status_code, 405)
        self.assertEqual(self.client.get(self._assign_url()).status_code, 405)

    def test_bulk_start_rolls_back_task_when_audit_record_fails(self):
        """ذرّية البدء الجماعي: فشل تسجيل التدقيق يتراجع عن حفظ المهمة فعلياً، والدفعة تتوقف
        بتوقف مهذّب ورسالة تحمل العدد المنجز الفعلي، لا بخطأ خادم يوحي بفشل الدفعة كلها."""
        before = AuditEvent.objects.filter(event_code="task_status_changed").count()
        with mock.patch("apps.tasks.views.record", side_effect=RuntimeError("audit unavailable")):
            response = self.client.post(self._start_url(), {"ids": [str(task.pk) for task in self.my_tasks]}, follow=True)
        self.assertEqual(response.status_code, 200)
        notes = [str(m) for m in response.context["messages"]]
        self.assertTrue(any("أُنجزت 0 من 3" in note for note in notes), f"الرسالة لا تطابق النتيجة الفعلية: {notes}")
        for task in self.my_tasks:
            task.refresh_from_db()
            self.assertEqual(task.status, Status.ASSIGNED, "تغيير حُفظ رغم فشل تسجيل التدقيق")
        after = AuditEvent.objects.filter(event_code="task_status_changed").count()
        self.assertEqual(after, before, "بقي سجل تدقيق جزئي بلا حفظ مقابل")

    def test_bulk_assign_rolls_back_when_audit_record_fails(self):
        """ذرّية الإسناد الجماعي: فشل تسجيل التدقيق يتراجع عن الإسناد فعلياً، والدفعة تتوقف
        بتوقف مهذّب ورسالة تحمل العدد المنجز الفعلي."""
        _login(self.client, "planner")
        before = AuditEvent.objects.filter(event_code="task_updated").count()
        with mock.patch("apps.tasks.views.record", side_effect=RuntimeError("audit unavailable")):
            response = self.client.post(
                self._assign_url(),
                {"ids": [str(task.pk) for task in self.my_tasks], "assignee": str(self.auditor2.pk)},
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        notes = [str(m) for m in response.context["messages"]]
        self.assertTrue(any("أُسندت 0 من 3" in note for note in notes), f"الرسالة لا تطابق النتيجة الفعلية: {notes}")
        for task in self.my_tasks:
            task.refresh_from_db()
            self.assertEqual(task.assignee, self.auditor, "إسنادٌ حُفظ رغم فشل تسجيل التدقيق")
        after = AuditEvent.objects.filter(event_code="task_updated").count()
        self.assertEqual(after, before, "بقي سجل تدقيق جزئي بلا حفظ مقابل")

    def test_bulk_start_later_item_failure_keeps_earlier_item_committed(self):
        """الذرّية لكل عنصر على حدة (التصميم المعتمد — نجاح جزئي): فشل أحد العناصر يوقف الدفعة
        برسالة تحمل العدد المنجز، وما قبله محفوظ بسجله وكل مهمة منجزة تساوي سجلاً واحداً —
        دون افتراض ترتيب معالجة المهام في الاستعلام. النداء الأول لتسجيل التدقيق حقيقي والثاني يفشل."""
        calls = {"count": 0}

        def flaky_record(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                return real_record(*args, **kwargs)
            raise RuntimeError("audit unavailable")

        with mock.patch("apps.tasks.views.record", side_effect=flaky_record):
            response = self.client.post(self._start_url(), {"ids": [str(task.pk) for task in self.my_tasks]}, follow=True)
        self.assertEqual(response.status_code, 200)
        notes = [str(m) for m in response.context["messages"]]
        self.assertTrue(any("أُنجزت 1 من 3" in note for note in notes), f"الرسالة لا تطابق النتيجة الفعلية: {notes}")
        self.assertEqual(calls["count"], 2, "لم يُعالَج عنصران قبل التوقف عند الفشل")
        tasks = [Task.objects.get(pk=task.pk) for task in self.my_tasks]
        in_progress = [task for task in tasks if task.status == Status.IN_PROGRESS]
        self.assertEqual(len(in_progress), 1, "عنصرٌ واحد فقط يُفترض أنه اكتمل حفظاً وتسجيلاً")
        events = AuditEvent.objects.filter(event_code="task_status_changed")
        self.assertEqual(events.count(), 1, "عدد سجلات التدقيق لا يطابق العناصر المكتملة")
        self.assertEqual(events.get().object_id, str(in_progress[0].pk), "السجل لا يعود للعنصر المكتمل")
        for task in tasks:
            if task.pk != in_progress[0].pk:
                self.assertEqual(task.status, Status.ASSIGNED, "عنصر فشل تسجيله بقيت حالته متغيرة")

    def test_bulk_assign_later_item_failure_keeps_earlier_item_committed(self):
        """ذرّية الإسناد لكل عنصر: نجاح عنصر (حفظ + سجل حقيقي) يبقى ثابتاً عند فشل تسجيل
        عنصر لاحق، والدفعة تتوقف برسالة تحذير تحمل العدد المنجز لا بخطأ 500 —
        دون افتراض ترتيب المهام في الاستعلام، والنداء الأول لتسجيل التدقيق حقيقي والثاني يفشل."""
        _login(self.client, "planner")
        before = AuditEvent.objects.filter(event_code="task_updated").count()
        calls = {"count": 0}

        def flaky_record(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                return real_record(*args, **kwargs)
            raise RuntimeError("audit unavailable")

        with mock.patch("apps.tasks.views.record", side_effect=flaky_record):
            response = self.client.post(
                self._assign_url(),
                {"ids": [str(task.pk) for task in self.my_tasks], "assignee": str(self.auditor2.pk)},
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        notes = [str(m) for m in response.context["messages"]]
        self.assertTrue(any("أُسندت 1 من 3" in note for note in notes), f"الرسالة لا تطابق النتيجة الفعلية: {notes}")
        self.assertEqual(calls["count"], 2, "لم يُعالَج عنصران قبل التوقف عند الفشل")
        tasks = [Task.objects.get(pk=task.pk) for task in self.my_tasks]
        assigned = [task for task in tasks if task.assignee_id == self.auditor2.id]
        self.assertEqual(len(assigned), 1, "مهمةٌ واحدة فقط يُفترض أنها أُسندت قبل الفشل")
        events = AuditEvent.objects.filter(event_code="task_updated")
        self.assertEqual(events.count() - before, 1, "عدد السجلات لا يطابق المهام المسندة")
        event = [e for e in events if e.object_id == str(assigned[0].pk)]
        self.assertEqual(len(event), 1, "سجل التدقيق لا يطابق المهمة المسندة فعلياً")
        for task in tasks:
            if task.pk != assigned[0].pk:
                self.assertEqual(task.assignee, self.auditor, "مهمة فشل تسجيلها تغيّر إسنادها")

    def test_bulk_assign_each_changed_task_matches_exactly_one_event(self):
        """اتساق الإسناد الجماعي: كل مهمة متغيرة تقابلها سجل تدقيق واحد بمطابقة المعرّف،
        والرسالة تعكس النتيجة الفعلية (نجاح كامل لأن كل المهام مؤهلة في نفس مهمة التدقيق).
        النجاح الجزئي نفسه مغطى في اختبار البدء الجماعي لاحقاً بالفشل في العنصر الثاني."""
        _login(self.client, "planner")
        before = AuditEvent.objects.filter(event_code="task_updated").count()
        response = self.client.post(
            self._assign_url(),
            {"ids": [str(task.pk) for task in self.my_tasks + self.other_tasks], "assignee": str(self.auditor2.pk)},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        notes = [str(m) for m in response.context["messages"]]
        self.assertTrue(any("أُسندت المهام المحددة" in note for note in notes), f"الرسالة لا تطابق النتيجة: {notes}")
        selected = self.my_tasks + self.other_tasks
        for task in selected:
            task.refresh_from_db()
            self.assertEqual(task.assignee, self.auditor2, f"المهمة {task.pk} لم تُسند")
        events = AuditEvent.objects.filter(event_code="task_updated")
        self.assertEqual(events.count() - before, len(selected), "عدد السجلات لا يطابق المهام المتغيرة")
        event_ids = {event.object_id for event in events}
        for task in selected:
            self.assertIn(str(task.pk), event_ids, f"المهمة {task.pk} بلا سجل تدقيق مقابل")


class JsBehaviorTests(SimpleTestCase):
    """سلوك JS الفعلي عبر حزام Node بلا اعتماديات (tests/js/app.test.js): OTP والشريط والتحديد والسمة."""

    def test_app_js_behavior_suite(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node غير متوفر في هذه البيئة")
        result = subprocess.run(
            [node, str(ROOT / "tests" / "js" / "app.test.js")],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(
            result.returncode, 0,
            "فشل حزام سلوك app.js:\n" + result.stdout + "\n" + result.stderr,
        )
        self.assertIn("failed: 0", result.stdout)
