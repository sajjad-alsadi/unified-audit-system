"""تنبيهات الإجراءات: إسناد مهمة، تغيّر حالتها، إسناد/سحب عضو (tasks/plan-notifications-coverage.md §3 السطور 12–14).

الأساس (S4-4.1): مفتاح الحدوث `occurrence_key` يضمن التفرّد في قاعدة البيانات للتنبيهات غير المؤرَّخة أيضاً (NULL في `due_date`
كان يُفلت من القيد)، والتنبيه يُنشأ داخل معاملة الإجراء نفسه فيفشل الإجراء بفشله.
"""
import threading
from datetime import date
from unittest import mock, skipUnless

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.engagements.models import Engagement, EngagementMember, next_sequence
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.universe.models import AuditableEntity
from apps.notifications.models import Event, Notification
from apps.notifications.service import notify
from apps.tasks.models import Status, Task
from tests.base import BaseUserTestCase, make_user
from tests.test_tasks_views import _login


class NotifyOccurrenceTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.user = make_user("auditor1", "auditor")

    def test_database_rejects_a_second_undated_row_for_the_same_occurrence(self):
        Notification.objects.create(recipient=self.user, event_code=Event.SECURITY_ALERT, target_type="user", target_id="1")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Notification.objects.create(recipient=self.user, event_code=Event.SECURITY_ALERT, target_type="user", target_id="1")

    def test_notify_is_idempotent_per_occurrence_and_new_key_makes_a_new_row(self):
        for _ in range(2):
            notify(Event.SECURITY_ALERT, recipients=[self.user], target_type="user", target_id="1")
        self.assertEqual(Notification.objects.count(), 1)
        notify(Event.SECURITY_ALERT, recipients=[self.user], target_type="user", target_id="1", occurrence_key="v2")
        self.assertEqual(Notification.objects.count(), 2)

    def test_dated_behaviour_is_unchanged(self):
        for due in (date(2026, 1, 1), date(2026, 1, 1), date(2026, 1, 2)):
            notify(Event.TASK_OVERDUE, recipients=[self.user], target_type="task", target_id="9", due_date=due)
        self.assertEqual(Notification.objects.count(), 2)

    def test_force_creates_a_new_row_each_time(self):
        for _ in range(2):
            notify(Event.SECURITY_ALERT, recipients=[self.user], target_type="user", target_id="1", force=True)
        self.assertEqual(Notification.objects.count(), 2)


class NotifyConcurrencyTests(TransactionTestCase):
    @skipUnless(connection.vendor == "postgresql", "السباق الحقيقي يلزمه PostgreSQL")
    def test_two_simultaneous_notifications_create_one_row(self):
        SeedRoles().handle()
        user = make_user("auditor1", "auditor")
        barrier = threading.Barrier(2)
        errors = []

        def work():
            try:
                barrier.wait()
                notify(Event.SECURITY_ALERT, recipients=[user], target_type="user", target_id="1")
            except Exception as error:  # noqa: BLE001 — يُجمَع ويُفحَص
                errors.append(error)
            finally:
                connection.close()

        threads = [threading.Thread(target=work) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(Notification.objects.filter(recipient=user).count(), 1)


class OccurrenceBackfillMigrationTests(TransactionTestCase):
    """الهجرة تملأ المفتاح للصفوف القائمة وتفكّ تكرارات غير المؤرَّخة الموروثة دون فقد صف."""

    def test_backfill_keeps_dated_rows_and_dedupes_legacy_undated_duplicates(self):
        executor = MigrationExecutor(connection)
        executor.migrate([("notifications", "0003_storagecapacitystate_alter_notification_event_code")])
        old_apps = executor.loader.project_state([("notifications", "0003_storagecapacitystate_alter_notification_event_code")]).apps
        SeedRoles().handle()
        user = make_user("legacy", "auditor")
        Old = old_apps.get_model("notifications", "Notification")
        due = date(2026, 3, 4)
        undated = [Old.objects.create(recipient_id=user.pk, event_code="security_alert", target_type="user", target_id="1") for _ in range(3)]
        dated = Old.objects.create(recipient_id=user.pk, event_code="task_overdue", target_type="task", target_id="2", due_date=due)
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes("notifications"))
        new_apps = executor.loader.project_state(executor.loader.graph.leaf_nodes("notifications")).apps
        New = new_apps.get_model("notifications", "Notification")
        self.assertEqual(New.objects.count(), 4, "لا صف يضيع")
        self.assertEqual(New.objects.get(pk=dated.pk).occurrence_key, due.isoformat())
        keys = sorted(New.objects.get(pk=row.pk).occurrence_key for row in undated)
        self.assertEqual(keys[0], "")
        self.assertTrue(all(key.startswith("legacy:") for key in keys[1:]))


class TaskAndTeamNotificationTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.auditor2 = make_user("auditor2", "auditor")
        entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan, sequence=1, activity_name="تدقيق حوكمة", quarter="q2", linked_entity=entity,
            audit_type="technical", audit_method="desk", mandatory_reference=MandatoryReference.objects.get(code="iso_27001"),
            planned_hours=120, created_by=self.head, updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2026, sequence=next_sequence(2026), quarter="q2", plan_item=item, division="financial_audit",
            title_ar="مهمة تدقيق", linked_entity=entity, engagement_type="technical", audit_method="desk",
            planned_hours=120, lead_supervisor=self.supervisor, created_by=self.head, updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        self.task = Task.objects.create(
            engagement=self.engagement, title_ar="مراجعة المصفوفة", assignee=self.auditor, assigned_by=self.supervisor,
            due_date=date(2026, 5, 20), created_by=self.supervisor, updated_by=self.supervisor,
        )

    def _notes(self, event, user=None):
        qs = Notification.objects.filter(event_code=event)
        return qs.filter(recipient=user) if user else qs

    def test_creating_a_task_notifies_the_assignee_only(self):
        _login(self.client, "planner")
        response = self.client.post(
            reverse("tasks:task_create", args=[self.engagement.pk]),
            {"title_ar": "فحص سجلات الوصول", "assignee": str(self.auditor.pk), "due_date": "2026-06-01", "planned_hours": "4"},
        )
        self.assertEqual(response.status_code, 302)
        new_task = Task.objects.exclude(pk=self.task.pk).get()
        notes = self._notes(Event.TASK_ASSIGNED)
        self.assertEqual([n.recipient for n in notes], [self.auditor])
        self.assertEqual((notes[0].target_type, notes[0].target_id), ("task", str(new_task.pk)))
        self.assertEqual(self._notes(Event.TASK_ASSIGNED, self.supervisor).count(), 0, "المنفِّذ لا يُنبَّه بفعله")

    def test_assigning_a_task_to_yourself_creates_no_notification(self):
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        _login(self.client, "planner")
        self.client.post(
            reverse("tasks:task_create", args=[self.engagement.pk]),
            {"title_ar": "مهمة ذاتية", "assignee": str(self.supervisor.pk), "due_date": "2026-06-01", "planned_hours": "4"},
        )
        self.assertEqual(self._notes(Event.TASK_ASSIGNED).count(), 0)

    def test_bulk_assign_notifies_the_new_assignee_per_task(self):
        auditor2 = self.auditor2
        EngagementMember.objects.create(engagement=self.engagement, user=auditor2)
        _login(self.client, "planner")
        self.client.post(reverse("tasks:task_bulk_assign"), {"ids": [str(self.task.pk)], "assignee": str(auditor2.pk)})
        self.task.refresh_from_db()
        self.assertEqual(self.task.assignee, auditor2)
        self.assertEqual([n.recipient for n in self._notes(Event.TASK_ASSIGNED)], [auditor2])

    def test_status_change_by_assignee_notifies_the_lead_supervisor_not_the_actor(self):
        _login(self.client, "auditor1")
        self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Status.IN_PROGRESS)
        self.assertEqual([n.recipient for n in self._notes(Event.TASK_STATUS_CHANGED)], [self.supervisor])

    def test_cancel_by_supervisor_notifies_the_assignee_not_the_actor(self):
        _login(self.client, "planner")
        self.client.post(reverse("tasks:task_cancel", args=[self.task.pk]), {"cancelled_reason": "لم تعد لازمة"})
        self.assertEqual([n.recipient for n in self._notes(Event.TASK_STATUS_CHANGED)], [self.auditor])

    def test_member_assign_and_remove_notify_the_member_only(self):
        _login(self.client, "planner")
        self.client.post(reverse("engagements:member_assign", args=[self.engagement.pk]), {"user": str(self.auditor2.pk), "role_in_team": "member"})
        self.assertEqual([n.recipient for n in self._notes(Event.ENGAGEMENT_MEMBER)], [self.auditor2])
        member = EngagementMember.objects.get(engagement=self.engagement, user=self.auditor2)
        self.client.post(reverse("engagements:member_remove", args=[self.engagement.pk, member.pk]))
        self.assertEqual(self._notes(Event.ENGAGEMENT_MEMBER, self.auditor2).count(), 2, "إسناد ثم سحب: تنبيهان مميَّزان")

    def test_notification_failure_fails_the_action_and_rolls_back(self):
        _login(self.client, "planner")
        with mock.patch("apps.notifications.service.notify", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("tasks:task_create", args=[self.engagement.pk]),
                    {"title_ar": "فحص", "assignee": str(self.auditor.pk), "due_date": "2026-06-01", "planned_hours": "4"},
                )
        self.assertEqual(Task.objects.count(), 1, "المهمة الجديدة تُسحب مع فشل التنبيه")
