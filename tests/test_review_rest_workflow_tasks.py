"""اختبارات إصلاحات جولة الملاحظات المتبقية لمحور المهام الفرعية (tasks)."""

from django.urls import reverse

from apps.engagements.models import Engagement, EngagementStatus
from apps.tasks.models import Status, Task

from tests import test_tasks_views as base_module
from tests.test_tasks_views import _login


class RestTaskTests(base_module.TaskViewTests):
    """يرث إعداد اختبارات واجهات المهام الفرعية دون إعادة تشغيل اختباراتها."""

    def _done_task(self):
        _login(self.client, "auditor1")
        self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        self.client.post(reverse("tasks:task_done", args=[self.task.pk]), {"actual_hours": "6"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.DONE)
        return self.task

    def test_assignee_cannot_change_tasks_after_engagement_closed(self):
        """م-21: لا بدء ولا إنجاز ولا ساعات بعد إغلاق مهمة التدقيق."""
        Engagement.objects.filter(pk=self.engagement.pk).update(status=EngagementStatus.COMPLETED)
        _login(self.client, "auditor1")
        self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.ASSIGNED)
        self.client.post(reverse("tasks:task_bulk_start"), {"ids": [str(self.task.pk)]})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.ASSIGNED)

    def test_assignee_cannot_reopen_done_task(self):
        """ن-27: إعادة فتح المنجزة قرار إداري؛ لا يجريها صاحبها عبر «استئناف»."""
        task = self._done_task()
        Task.objects.filter(pk=task.pk).update(reopen_reason="سبب قديم")
        self.client.post(reverse("tasks:task_resume", args=[task.pk]))
        self.client.post(reverse("tasks:task_start", args=[task.pk]))
        task.refresh_from_db()
        self.assertEqual(task.status, Status.DONE)

    def test_reopen_clears_completed_at_and_redo_needs_new_reason(self):
        """ن-27: إعادة الفتح تمسح تاريخ الإنجاز، والإنجاز التالي يمسح السبب القديم."""
        task = self._done_task()
        _login(self.client, "planner")
        self.client.post(reverse("tasks:task_reopen", args=[task.pk]), {"reopen_reason": "خطأ في الساعات"})
        task.refresh_from_db()
        self.assertEqual(task.status, Status.IN_PROGRESS)
        self.assertIsNone(task.completed_at)
        _login(self.client, "auditor1")
        self.client.post(reverse("tasks:task_done", args=[task.pk]), {"actual_hours": "7"})
        task.refresh_from_db()
        self.assertEqual(task.status, Status.DONE)
        self.assertIsNotNone(task.completed_at)
        self.assertEqual(task.reopen_reason, "")


for _name in [name for name in vars(base_module.TaskViewTests) if name.startswith("test_")]:
    if _name not in vars(RestTaskTests):
        setattr(RestTaskTests, _name, None)
