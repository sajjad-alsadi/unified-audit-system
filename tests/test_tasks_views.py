from datetime import date

from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import next_sequence
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.tasks.models import Status
from apps.tasks.models import Task
from apps.universe.models import AuditableEntity

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class TaskViewTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.other_supervisor = make_user("planner2", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.auditor2 = make_user("auditor2", "auditor")
        self.viewer = make_user("watcher", "viewer")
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
        self.task = Task.objects.create(
            engagement=self.engagement,
            title_ar="مراجعة مصفوفة الصلاحيات",
            assignee=self.auditor,
            assigned_by=self.supervisor,
            due_date=date(2026, 5, 20),
            created_by=self.supervisor,
            updated_by=self.supervisor,
        )

    def _create_data(self, **extra):
        data = {
            "title_ar": "فحص سجلات الوصول",
            "assignee": str(self.auditor.pk),
            "due_date": "2026-06-01",
            "planned_hours": "4",
        }
        data.update(extra)
        return data

    def test_lead_supervisor_creates_task(self):
        _login(self.client, "planner")
        response = self.client.post(reverse("tasks:task_create", args=[self.engagement.pk]), self._create_data())
        self.assertEqual(response.status_code, 302)
        task = Task.objects.get(title_ar="فحص سجلات الوصول")
        self.assertEqual(task.status, Status.ASSIGNED)
        self.assertEqual(task.assignee, self.auditor)
        self.assertEqual(task.assigned_by, self.supervisor)
        self.assertInAuditLog("task_created")

    def test_head_can_manage_tasks(self):
        _login(self.client, "chief")
        response = self.client.post(reverse("tasks:task_create", args=[self.engagement.pk]), self._create_data())
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Task.objects.filter(title_ar="فحص سجلات الوصول").exists())

    def test_supervisor_outside_engagement_cannot_create(self):
        _login(self.client, "planner2")
        self.client.post(reverse("tasks:task_create", args=[self.engagement.pk]), self._create_data())
        self.assertFalse(Task.objects.filter(title_ar="فحص سجلات الوصول").exists())

    def test_create_refused_for_terminal_engagement(self):
        Engagement.objects.filter(pk=self.engagement.pk).update(status="cancelled")
        _login(self.client, "planner")
        self.client.post(reverse("tasks:task_create", args=[self.engagement.pk]), self._create_data())
        self.assertFalse(Task.objects.filter(title_ar="فحص سجلات الوصول").exists())

    def test_assignee_starts_and_completes_with_hours(self):
        _login(self.client, "auditor1")
        self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.IN_PROGRESS)
        self.assertInAuditLog("task_status_changed", username="auditor1")
        self.client.post(reverse("tasks:task_done", args=[self.task.pk]), {"actual_hours": "6"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.DONE)
        self.assertEqual(self.task.actual_hours, 6)
        self.assertInAuditLog("task_hours_recorded", username="auditor1")

    def test_done_without_hours_is_refused(self):
        _login(self.client, "auditor1")
        self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        self.client.post(reverse("tasks:task_done", args=[self.task.pk]), {})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.IN_PROGRESS)

    def test_non_assignee_cannot_transition(self):
        _login(self.client, "auditor2")
        self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.ASSIGNED)

    def test_block_requires_reason_then_resume(self):
        _login(self.client, "auditor1")
        self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        self.client.post(reverse("tasks:task_block", args=[self.task.pk]), {})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.IN_PROGRESS)
        self.client.post(reverse("tasks:task_block", args=[self.task.pk]), {"blocked_reason": "انتظار بيانات الجهة"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.BLOCKED)
        self.assertEqual(self.task.blocked_reason, "انتظار بيانات الجهة")
        self.client.post(reverse("tasks:task_resume", args=[self.task.pk]))
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.IN_PROGRESS)

    def test_reopen_by_assigner_only_with_reason(self):
        _login(self.client, "auditor1")
        self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        self.client.post(reverse("tasks:task_done", args=[self.task.pk]), {"actual_hours": "6"})
        _login(self.client, "auditor1")
        self.client.post(reverse("tasks:task_reopen", args=[self.task.pk]), {"reopen_reason": "محاولة غير مصرحة"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.DONE)
        _login(self.client, "planner")
        self.client.post(reverse("tasks:task_reopen", args=[self.task.pk]), {})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.DONE)
        self.client.post(reverse("tasks:task_reopen", args=[self.task.pk]), {"reopen_reason": "خطأ في تسجيل الساعات"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.IN_PROGRESS)
        self.assertEqual(self.task.reopen_reason, "خطأ في تسجيل الساعات")
        self.assertInAuditLog("task_reopened", username="planner")

    def test_cancel_by_assigner_with_reason(self):
        _login(self.client, "planner")
        self.client.post(reverse("tasks:task_cancel", args=[self.task.pk]), {})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.ASSIGNED)
        self.client.post(reverse("tasks:task_cancel", args=[self.task.pk]), {"cancelled_reason": "خرج عن نطاق المهمة"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.CANCELLED)
        self.assertInAuditLog("task_cancelled", username="planner")

    def test_viewer_forbidden_and_tasks_hidden(self):
        _login(self.client, "watcher")
        response = self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        self.assertEqual(response.status_code, 403)
        response = self.client.get(reverse("engagements:engagement_detail", args=[self.engagement.pk]), {"tab": "tasks"})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "مراجعة مصفوفة الصلاحيات")

    def test_my_tasks_lists_only_assignee_tasks(self):
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks"))
        self.assertContains(response, "مراجعة مصفوفة الصلاحيات")
        _login(self.client, "auditor2")
        response = self.client.get(reverse("tasks:my_tasks"))
        self.assertNotContains(response, "مراجعة مصفوفة الصلاحيات")

    def test_my_tasks_status_filter(self):
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks"), {"status": "done"})
        self.assertNotContains(response, "مراجعة مصفوفة الصلاحيات")
        response = self.client.get(reverse("tasks:my_tasks"), {"status": "assigned"})
        self.assertContains(response, "مراجعة مصفوفة الصلاحيات")

    def test_my_tasks_engagement_filter(self):
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks"), {"engagement": str(self.engagement.pk)})
        self.assertContains(response, "مراجعة مصفوفة الصلاحيات")
        response = self.client.get(reverse("tasks:my_tasks"), {"engagement": "not-a-uuid"})
        self.assertNotContains(response, "مراجعة مصفوفة الصلاحيات")

    def test_my_tasks_overdue_badge_and_filter(self):
        Task.objects.filter(pk=self.task.pk).update(due_date=date(2025, 1, 1))
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks"))
        self.assertContains(response, "متأخرة")
        response = self.client.get(reverse("tasks:my_tasks"), {"overdue": "1"})
        self.assertContains(response, "مراجعة مصفوفة الصلاحيات")
        Task.objects.filter(pk=self.task.pk).update(due_date=date(2027, 6, 1))
        response = self.client.get(reverse("tasks:my_tasks"), {"overdue": "1"})
        self.assertNotContains(response, "مراجعة مصفوفة الصلاحيات")

    def test_my_tasks_page_renders_in_english(self):
        _login(self.client, "auditor1")
        response = self.client.get("/en/tasks/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "My tasks")
        self.assertContains(response, "All statuses")
        self.assertContains(response, "مراجعة مصفوفة الصلاحيات")
        self.assertContains(response, 'dir="ltr"')
        self.assertNotContains(response, "مهامي")

    def test_my_tasks_board_view_renders_columns(self):
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks"), {"view": "board"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "kanban")
        self.assertContains(response, "مراجعة مصفوفة الصلاحيات")

    def test_my_tasks_htmx_request_returns_partial(self):
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks"), HTTP_HX_REQUEST="true")
        self.assertTemplateUsed(response, "tasks/_my_results.html")
        self.assertContains(response, "مراجعة مصفوفة الصلاحيات")
        self.assertNotContains(response, "<html")
        self.assertNotContains(response, "uas-filters")

    def test_my_tasks_full_page_has_unified_filters(self):
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks"))
        self.assertContains(response, 'class="uas-filters"')
        self.assertContains(response, 'hx-get="')
        self.assertContains(response, 'hx-target="#tasks-results"')
        self.assertContains(response, '<div id="tasks-results" tabindex="-1" data-swap-focus>')

    def test_my_tasks_forbidden_for_viewer(self):
        _login(self.client, "watcher")
        response = self.client.get(reverse("tasks:my_tasks"))
        self.assertEqual(response.status_code, 403)

    def test_nav_link_visibility(self):
        _login(self.client, "auditor1")
        response = self.client.get(reverse("core:dashboard"))
        self.assertContains(response, reverse("tasks:my_tasks"))
        _login(self.client, "watcher")
        response = self.client.get(reverse("core:dashboard"))
        self.assertNotContains(response, reverse("tasks:my_tasks"))

    def test_team_member_sees_tasks_in_detail(self):
        _login(self.client, "auditor1")
        response = self.client.get(reverse("engagements:engagement_detail", args=[self.engagement.pk]), {"tab": "tasks"})
        self.assertContains(response, "مراجعة مصفوفة الصلاحيات")
        self.assertContains(response, "المهام الفرعية")

    def _create_page_of_tasks(self):
        for index in range(26):
            Task.objects.create(
                engagement=self.engagement,
                title_ar=f"مهمة ترقيم {index}",
                assignee=self.auditor,
                assigned_by=self.supervisor,
                due_date=date(2026, 6, 1),
                created_by=self.supervisor,
                updated_by=self.supervisor,
            )

    def test_my_tasks_list_view_paginates_results(self):
        self._create_page_of_tasks()
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks"))
        self.assertContains(response, 'class="uas-pager"')
        self.assertContains(response, "1 / 2")

    def test_my_tasks_status_announces_total_not_page_size(self):
        self._create_page_of_tasks()
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks"))
        self.assertContains(response, ": <bdi>27</bdi>")
        self.assertContains(response, 'href="?page=2"')
        response = self.client.get(reverse("tasks:my_tasks"), {"page": "2"})
        self.assertContains(response, "2 / 2")
        self.assertNotContains(response, "مراجعة مصفوفة الصلاحيات")

    def test_my_tasks_board_view_has_no_pager(self):
        self._create_page_of_tasks()
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks"), {"view": "board"})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'class="uas-pager"')
        self.assertContains(response, "مراجعة مصفوفة الصلاحيات")

    def test_my_tasks_htmx_partial_includes_pager(self):
        self._create_page_of_tasks()
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks"), HTTP_HX_REQUEST="true")
        self.assertTemplateUsed(response, "tasks/_my_results.html")
        self.assertContains(response, 'class="uas-pager"')
        self.assertContains(response, 'hx-target="#tasks-results"')



class TaskViewEdgeCaseTests(TaskViewTests):
    def test_create_task_with_invalid_form_rerenders(self):
        _login(self.client, "planner")
        response = self.client.post(
            reverse("tasks:task_create", args=[self.engagement.pk]), self._create_data(due_date="not-a-date")
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "id_due_date_error")
        self.assertEqual(Task.objects.filter(title_ar="فحص سجلات الوصول").count(), 0)

    def test_edit_task_updates_fields_and_audits(self):
        _login(self.client, "planner")
        response = self.client.get(reverse("tasks:task_edit", args=[self.task.pk]))
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            reverse("tasks:task_edit", args=[self.task.pk]),
            {"title_ar": "مراجعة مصفوفة الصلاحيات المعدّلة", "assignee": str(self.auditor.pk), "due_date": "2026-05-25", "planned_hours": "8"},
        )
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.title_ar, "مراجعة مصفوفة الصلاحيات المعدّلة")
        self.assertEqual(self.task.due_date, date(2026, 5, 25))
        self.assertInAuditLog("task_updated", username="planner")

    def test_edit_task_with_invalid_form_rerenders(self):
        _login(self.client, "planner")
        response = self.client.post(
            reverse("tasks:task_edit", args=[self.task.pk]),
            {"title_ar": "", "assignee": str(self.auditor.pk), "due_date": "2026-05-25", "planned_hours": "8"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "id_title_ar_error")
        self.task.refresh_from_db()
        self.assertEqual(self.task.title_ar, "مراجعة مصفوفة الصلاحيات")

    def _set_status(self, **fields):
        Task.objects.filter(pk=self.task.pk).update(**fields)
        self.task.refresh_from_db()

    def test_cancel_without_reason_is_refused(self):
        _login(self.client, "planner")
        response = self.client.post(reverse("tasks:task_cancel", args=[self.task.pk]), {})
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.ASSIGNED)

    def test_cancel_from_done_is_refused(self):
        self._set_status(status=Status.DONE, actual_hours=5)
        _login(self.client, "planner")
        response = self.client.post(reverse("tasks:task_cancel", args=[self.task.pk]), {"cancelled_reason": "محاولة متأخرة"})
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.DONE)

    def test_reopen_without_reason_is_refused(self):
        self._set_status(status=Status.DONE, actual_hours=5)
        _login(self.client, "planner")
        response = self.client.post(reverse("tasks:task_reopen", args=[self.task.pk]), {})
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.DONE)

    def test_start_from_done_without_reason_is_refused(self):
        self._set_status(status=Status.DONE, actual_hours=5)
        _login(self.client, "auditor1")
        response = self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.DONE)

    def test_resume_from_cancelled_is_refused(self):
        self._set_status(status=Status.CANCELLED, cancelled_reason="انتهت المهمة التدقيقية")
        _login(self.client, "auditor1")
        response = self.client.post(reverse("tasks:task_resume", args=[self.task.pk]))
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.CANCELLED)

    def test_block_from_done_is_refused(self):
        self._set_status(status=Status.DONE, actual_hours=5)
        _login(self.client, "auditor1")
        response = self.client.post(reverse("tasks:task_block", args=[self.task.pk]), {"blocked_reason": "محاولة متأخرة"})
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.DONE)

    def test_done_from_assigned_is_refused(self):
        _login(self.client, "auditor1")
        response = self.client.post(reverse("tasks:task_done", args=[self.task.pk]), {"actual_hours": "3"})
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.ASSIGNED)

    def test_done_without_hours_is_refused(self):
        _login(self.client, "auditor1")
        self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        response = self.client.post(reverse("tasks:task_done", args=[self.task.pk]), {})
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.IN_PROGRESS)

    def test_export_with_malformed_engagement_filter_returns_empty_workbook(self):
        _login(self.client, "auditor1")
        response = self.client.get(reverse("tasks:my_tasks_export"), {"engagement": "not-a-uuid"})
        self.assertEqual(response.status_code, 200)
