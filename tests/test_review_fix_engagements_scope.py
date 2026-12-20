"""ع-06: نطاق تعديل مهمة التدقيق (PRD 9.1، 9.3).

مسؤول شعبة أخرى لا يعدّل المهمة ولا فريقها ولا حالتها ولا برنامجها؛ لا إسناد ذاتي إلا لمدير القسم؛
الشعبة لا يغيّرها إلا المدير؛ إدارة المهام الفرعية لا تتجاوز نطاق المهمة.
"""

from datetime import date

from django.urls import reverse

from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import EngagementStatus
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.tasks.models import Status as TaskStatus
from apps.tasks.models import Task

from tests.base import BaseUserTestCase
from tests.base import make_user
from tests.test_review_fix_engagements_atomic import EngagementFixtureMixin
from tests.test_review_fix_engagements_atomic import login


def _edit_data(**overrides):
    data = {"division": "financial_audit", "title_ar": "عنوان معدل", "title_en": "", "objective": "", "scope": ""}
    data.update(overrides)
    return data


class OtherDivisionSupervisorTests(EngagementFixtureMixin, BaseUserTestCase):
    """مسؤول شعبة تقنية المعلومات أمام مهمة الشعبة المالية: 403 ولا تغيير."""

    def setUp(self):
        super().setUp()
        self.make_fixture()
        login(self.client, "it_planner")

    def test_cannot_open_or_post_edit(self):
        url = reverse("engagements:engagement_edit", args=[self.engagement.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, _edit_data(division="it_payment_systems")).status_code, 403)
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.division, "financial_audit")
        self.assertEqual(self.engagement.title_ar, "مهمة تدقيق العمليات المالية")

    def test_cannot_assign_self_or_others(self):
        url = reverse("engagements:member_assign", args=[self.engagement.pk])
        for user in (self.it_supervisor, self.auditor):
            response = self.client.post(url, {"user": str(user.pk), "role_in_team": "member"})
            self.assertEqual(response.status_code, 403)
        self.assertFalse(EngagementMember.objects.filter(engagement=self.engagement).exists())

    def test_cannot_remove_member(self):
        member = EngagementMember.objects.create(engagement=self.engagement, user=self.auditor, assigned_by=self.supervisor)
        response = self.client.post(reverse("engagements:member_remove", args=[self.engagement.pk, member.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(EngagementMember.objects.filter(pk=member.pk).exists())

    def test_cannot_start_move_to_review_or_reopen(self):
        response = self.client.post(reverse("engagements:engagement_start", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 403)
        Engagement.objects.filter(pk=self.engagement.pk).update(status=EngagementStatus.IN_PROGRESS)
        response = self.client.post(reverse("engagements:engagement_under_review", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 403)
        Engagement.objects.filter(pk=self.engagement.pk).update(status=EngagementStatus.UNDER_REVIEW)
        response = self.client.post(reverse("engagements:engagement_reopen", args=[self.engagement.pk]), {"reason": "محاولة"})
        self.assertEqual(response.status_code, 403)
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.status, EngagementStatus.UNDER_REVIEW)

    def test_cannot_touch_work_program(self):
        response = self.client.post(reverse("engagements:work_program_create", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(WorkProgram.objects.filter(engagement=self.engagement).exists())
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        procedure = WorkProgramProcedure.objects.create(work_program=program, sequence=1, description="إجراء أصلي")
        response = self.client.post(
            reverse("engagements:procedure_add", args=[self.engagement.pk]), {"sequence": "2", "description": "إجراء دخيل"}
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            reverse("engagements:procedure_edit", args=[self.engagement.pk, procedure.pk]),
            {"sequence": "1", "description": "وصف دخيل"},
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post(reverse("engagements:procedure_remove", args=[self.engagement.pk, procedure.pk]))
        self.assertEqual(response.status_code, 403)
        procedure.refresh_from_db()
        self.assertEqual(procedure.description, "إجراء أصلي")
        self.assertFalse(procedure.is_deleted)
        self.assertEqual(WorkProgramProcedure.objects.filter(work_program=program).count(), 1)

    def test_detail_hides_management_controls(self):
        response = self.client.get(reverse("engagements:engagement_detail", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_manage"])
        response = self.client.get(reverse("engagements:work_program", args=[self.engagement.pk]))
        self.assertFalse(response.context["can_manage"])


class InScopeEditingTests(EngagementFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.make_fixture()

    def test_same_division_supervisor_can_edit_but_not_change_division(self):
        make_user("fin_planner2", "supervisor", division="financial_audit")
        login(self.client, "fin_planner2")
        response = self.client.post(
            reverse("engagements:engagement_edit", args=[self.engagement.pk]), _edit_data(division="it_payment_systems")
        )
        self.assertEqual(response.status_code, 302)
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.title_ar, "عنوان معدل")
        self.assertEqual(self.engagement.division, "financial_audit")

    def test_lead_supervisor_cannot_change_division(self):
        login(self.client, "planner")
        response = self.client.get(reverse("engagements:engagement_edit", args=[self.engagement.pk]))
        self.assertTrue(response.context["form"].fields["division"].disabled)
        self.client.post(reverse("engagements:engagement_edit", args=[self.engagement.pk]), _edit_data(division="control"))
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.division, "financial_audit")

    def test_head_can_change_division(self):
        login(self.client, "chief")
        response = self.client.post(
            reverse("engagements:engagement_edit", args=[self.engagement.pk]), _edit_data(division="control")
        )
        self.assertEqual(response.status_code, 302)
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.division, "control")
        self.assertInAuditLog("engagement_updated", username="chief")

    def test_supervisor_cannot_assign_self(self):
        login(self.client, "planner")
        response = self.client.post(
            reverse("engagements:member_assign", args=[self.engagement.pk]),
            {"user": str(self.supervisor.pk), "role_in_team": "lead_supervisor"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EngagementMember.objects.filter(engagement=self.engagement, user=self.supervisor).exists())

    def test_head_assigns_supervisor_and_self(self):
        login(self.client, "chief")
        url = reverse("engagements:member_assign", args=[self.engagement.pk])
        self.client.post(url, {"user": str(self.supervisor.pk), "role_in_team": "lead_supervisor"})
        self.client.post(url, {"user": str(self.head.pk), "role_in_team": "member"})
        self.assertTrue(EngagementMember.objects.filter(engagement=self.engagement, user=self.supervisor).exists())
        self.assertTrue(EngagementMember.objects.filter(engagement=self.engagement, user=self.head).exists())


class TaskScopeTests(EngagementFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.make_fixture()
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        self.task = Task.objects.create(
            engagement=self.engagement,
            title_ar="مراجعة القيود",
            assignee=self.auditor,
            assigned_by=self.supervisor,
            due_date=date(2026, 5, 20),
            created_by=self.supervisor,
            updated_by=self.supervisor,
        )

    def test_other_division_supervisor_cannot_create_or_edit_tasks(self):
        login(self.client, "it_planner")
        self.client.post(
            reverse("tasks:task_create", args=[self.engagement.pk]),
            {"title_ar": "مهمة دخيلة", "assignee": str(self.auditor.pk), "due_date": "2026-06-01"},
        )
        self.client.post(reverse("tasks:task_edit", args=[self.task.pk]), {"title_ar": "عنوان دخيل", "due_date": "2026-06-01"})
        self.assertEqual(Task.objects.filter(engagement=self.engagement).count(), 1)
        self.task.refresh_from_db()
        self.assertEqual(self.task.title_ar, "مراجعة القيود")

    def test_tasks_of_deleted_engagement_cannot_be_managed(self):
        Engagement.objects.filter(pk=self.engagement.pk).update(is_deleted=True)
        login(self.client, "planner")
        self.client.post(reverse("tasks:task_edit", args=[self.task.pk]), {"title_ar": "عنوان بعد الحذف", "due_date": "2026-06-01"})
        self.client.post(reverse("tasks:task_cancel", args=[self.task.pk]), {"cancelled_reason": "بعد الحذف"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.title_ar, "مراجعة القيود")
        self.assertEqual(self.task.status, TaskStatus.ASSIGNED)

    def test_tasks_of_closed_engagement_cannot_be_edited_or_cancelled(self):
        Engagement.objects.filter(pk=self.engagement.pk).update(status=EngagementStatus.COMPLETED)
        login(self.client, "planner")
        self.client.post(reverse("tasks:task_edit", args=[self.task.pk]), {"title_ar": "عنوان بعد الإغلاق", "due_date": "2026-06-01"})
        self.client.post(reverse("tasks:task_cancel", args=[self.task.pk]), {"cancelled_reason": "بعد الإغلاق"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.title_ar, "مراجعة القيود")
        self.assertEqual(self.task.status, TaskStatus.ASSIGNED)

    def test_lead_supervisor_still_manages_tasks(self):
        login(self.client, "planner")
        self.client.post(reverse("tasks:task_edit", args=[self.task.pk]), {"title_ar": "عنوان معدل", "due_date": "2026-06-01"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.title_ar, "عنوان معدل")
