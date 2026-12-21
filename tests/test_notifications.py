from datetime import date
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.core import mail
from django.core.mail.backends.base import BaseEmailBackend
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import next_sequence
from apps.findings.models import Finding, RootCauseCategory
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import Recommendation
from apps.findings.models import RiskCategory
from apps.findings.models import Source
from apps.findings.models import Status
from django.conf import settings

from apps.notifications.models import Event
from apps.notifications.models import Notification
from apps.notifications.models import NotificationPreference
from apps.notifications.scan import run_scan
from apps.notifications.service import notify
from apps.notifications.service import notify_security
from apps.notifications.service import retry_pending_emails
from apps.notifications.service import target_url
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.tasks.models import Task
from apps.universe.models import AuditableEntity
from apps.universe.models import RiskAssessment
from apps.universe.models import add_months

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


class FailingEmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        raise ConnectionError("SMTP unavailable")


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class NotificationsSetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.sysadmin = make_user("sysroot", "sysadmin")
        self.entity = AuditableEntity.objects.create(
            name_ar="قسم تقنية المعلومات", entity_type="department"
        )
        self.other_entity = AuditableEntity.objects.create(
            name_ar="شعبة التسويات", entity_type="department"
        )
        self.auditee = make_user("client1", "auditee", entity=self.entity)
        self.other_auditee = make_user("client2", "auditee", entity=self.other_entity)
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(
            year=2026, title_ar="الخطة السنوية", created_by=self.head
        )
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
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        self.finding = self.create_finding()
        self.recommendation = self.create_recommendation(self.finding)

    def create_finding(self, **overrides):
        params = dict(
            engagement=self.engagement,
            title_ar="غياب مصفوفة صلاحيات مُحدَّثة",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُحدَّث المصفوفة منذ عامين.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="وصول غير مُصرَّح به إلى الأنظمة الحساسة.",
            statement="لا توجد مصفوفة صلاحيات معتمدة ومُحدَّثة.",
            recommendation_summary="تحديث المصفوفة واعتمادها سنوياً.",
            prepared_by=self.auditor,
        )
        params.update(overrides)
        return Finding.objects.create(**params)

    def create_recommendation(self, finding, **overrides):
        params = dict(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يُوصى بتحديث مصفوفة الصلاحيات واعتمادها سنوياً.",
        )
        params.update(overrides)
        return Recommendation.objects.create(**params)

    def create_approved_finding(self, **overrides):
        finding = self.create_finding(**overrides)
        self.create_recommendation(finding)
        finding.submitted_at = timezone.now()
        finding.submitted_by = finding.prepared_by
        finding.status = Status.APPROVED
        finding.approved_by = self.supervisor
        finding.approved_at = timezone.now()
        finding.save()
        return finding

    def make_task(self, **overrides):
        params = dict(
            engagement=self.engagement,
            title_ar="مهمة متابعة",
            assignee=self.auditor,
            assigned_by=self.supervisor,
            due_date=timezone.localdate() - timedelta(days=1),
        )
        params.update(overrides)
        return Task.objects.create(**params)

    def notify_finding(self, event_code, recipient, **kwargs):
        return notify(
            event_code,
            recipients=[recipient],
            target_type="finding",
            target_id=self.finding.id,
            **kwargs,
        )


class NotificationModelTests(NotificationsSetup):
    def test_notify_creates_one_notification_per_recipient(self):
        # البريد يُرسل بعد ثبات المعاملة (ن-41)
        with self.captureOnCommitCallbacks(execute=True):
            created = self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        self.assertEqual(len(created), 1)
        notification = created[0]
        self.assertEqual(notification.recipient, self.auditee)
        self.assertEqual(notification.event_code, Event.RESPONSE_STARTED)
        self.assertEqual(notification.target_type, "finding")
        self.assertFalse(notification.is_read)
        self.assertIsNotNone(notification.emailed_at)

    def test_notify_is_idempotent_for_same_period(self):
        self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        created = self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        self.assertEqual(created, [])
        self.assertEqual(Notification.objects.count(), 1)

    def test_notify_skips_unsaved_users(self):
        created = self.notify_finding(Event.RESPONSE_STARTED, User(username="ghost"))
        self.assertEqual(created, [])

    def test_muted_event_is_not_created(self):
        NotificationPreference.objects.create(user=self.auditee, disabled_events=[Event.RESPONSE_STARTED])
        created = self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        self.assertEqual(created, [])
        self.assertEqual(Notification.objects.count(), 0)

    def test_security_alert_cannot_be_muted(self):
        NotificationPreference.objects.create(user=self.head, disabled_events=[Event.SECURITY_ALERT])
        created = notify_security(target_user=self.auditee, detail="فحص")
        self.assertEqual(len(created), 1)

    def test_preferences_view_saves_and_mutes(self):
        _login(self.client, "client1")
        url = reverse("notifications:preferences")
        response = self.client.post(url, {"events": [Event.RESPONSE_STARTED]})
        self.assertEqual(response.status_code, 302)
        preference = NotificationPreference.objects.get(user=self.auditee)
        self.assertIn(Event.RESPONSE_OVERDUE, preference.disabled_events)
        self.assertNotIn(Event.SECURITY_ALERT, preference.disabled_events)
        self.assertInAuditLog("notification_preferences_updated", username="client1")
        created = self.notify_finding(Event.RESPONSE_OVERDUE, self.auditee)
        self.assertEqual(created, [])
        created = self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        self.assertEqual(len(created), 1)

    def test_mark_read_sets_read_at_once(self):
        notification = self.notify_finding(Event.RESPONSE_STARTED, self.auditee)[0]
        self.assertTrue(notification.mark_read(self.auditee))
        notification.refresh_from_db()
        self.assertTrue(notification.is_read)
        self.assertFalse(notification.mark_read(self.auditee))

    def test_mark_read_by_other_recipient_denied(self):
        from django.core.exceptions import PermissionDenied

        notification = self.notify_finding(Event.RESPONSE_STARTED, self.auditee)[0]
        with self.assertRaises(PermissionDenied):
            notification.mark_read(self.other_auditee)


class EmailDeliveryTests(NotificationsSetup):
    def test_email_event_sends_email_and_sets_emailed_at(self):
        with self.captureOnCommitCallbacks(execute=True):
            created = self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        self.assertEqual(len(mail.outbox), 1)
        created[0].refresh_from_db()
        self.assertIsNotNone(created[0].emailed_at)

    def test_email_body_is_generic_and_has_reference_and_link(self):
        with self.captureOnCommitCallbacks(execute=True):
            created = self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        message = mail.outbox[0]
        self.assertIn(self.finding.finding_number, message.body)
        self.assertIn(target_url(created[0]), message.body)
        self.assertNotIn(self.finding.title_ar, message.body)
        self.assertNotIn(self.finding.statement, message.body)

    def test_system_only_event_does_not_send_email(self):
        self.notify_finding(Event.RESPONSE_OVERDUE, self.auditee)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(EMAIL_BACKEND="tests.test_notifications.FailingEmailBackend")
    def test_email_failure_does_not_fail_the_action(self):
        with self.captureOnCommitCallbacks(execute=True):
            created = self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        self.assertEqual(len(created), 1)
        created[0].refresh_from_db()
        self.assertIsNone(created[0].emailed_at)

    def test_retry_pending_emails_sends_failed_notifications(self):
        with override_settings(EMAIL_BACKEND="tests.test_notifications.FailingEmailBackend"):
            with self.captureOnCommitCallbacks(execute=True):
                self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        retried = retry_pending_emails()
        self.assertEqual(retried, 1)
        notification = Notification.objects.get()
        self.assertIsNotNone(notification.emailed_at)
        self.assertEqual(len(mail.outbox), 1)


class ScanTests(NotificationsSetup):
    def _finding_sent_to_auditee(self, deadline_delta):
        finding = self.create_approved_finding()
        finding.status = Status.SENT_TO_AUDITEE
        finding.sent_to_auditee_at = timezone.now()
        finding.response_deadline = timezone.now() + deadline_delta
        finding.save()
        return finding

    def test_deadline_reminder_notifies_auditee_with_email(self):
        self._finding_sent_to_auditee(timedelta(days=1))
        created, retried = run_scan()
        reminders = Notification.objects.filter(
            event_code=Event.RESPONSE_DEADLINE_REMINDER, recipient=self.auditee
        )
        self.assertEqual(reminders.count(), 1)
        self.assertEqual(reminders.get().due_date, timezone.localdate() + timedelta(days=1))
        self.assertEqual(len(mail.outbox), 1)

    def test_scan_is_idempotent(self):
        self._finding_sent_to_auditee(timedelta(days=1))
        first, _ = run_scan()
        second, _ = run_scan()
        self.assertTrue(first)
        self.assertEqual(second, [])
        self.assertEqual(Notification.objects.count(), len(first))

    def test_response_overdue_notifies_watchers_not_auditee(self):
        self._finding_sent_to_auditee(timedelta(days=-1))
        created, _ = run_scan()
        recipients = set(
            Notification.objects.filter(event_code=Event.RESPONSE_OVERDUE).values_list(
                "recipient__username", flat=True
            )
        )
        self.assertEqual(recipients, {"chief", "planner", "auditor1"})
        self.assertFalse(
            Notification.objects.filter(
                event_code=Event.RESPONSE_OVERDUE, recipient=self.auditee
            ).exists()
        )

    def test_closure_overdue_milestones_30_60_90(self):
        finding = self.create_approved_finding()
        Finding.objects.filter(pk=finding.pk).update(
            closure_due_date=timezone.localdate() - timedelta(days=95)
        )
        created, _ = run_scan()
        due_dates = set(
            Notification.objects.filter(
                event_code=Event.CLOSURE_OVERDUE, recipient=self.head
            ).values_list("due_date", flat=True)
        )
        closure_due = timezone.localdate() - timedelta(days=95)
        self.assertEqual(
            due_dates,
            {
                closure_due + timedelta(days=30),
                closure_due + timedelta(days=60),
                closure_due + timedelta(days=90),
            },
        )

    def test_task_overdue_notifies_assignee_weekly(self):
        self.make_task()
        today = timezone.localdate()
        monday = today - timedelta(days=today.weekday())
        created, _ = run_scan(today)
        self.assertTrue(
            Notification.objects.filter(
                event_code=Event.TASK_OVERDUE, recipient=self.auditor, due_date=monday
            ).exists()
        )
        run_scan(today + timedelta(days=7))
        overdue = Notification.objects.filter(
            event_code=Event.TASK_OVERDUE, recipient=self.auditor
        )
        self.assertEqual(overdue.count(), 2)

    def test_done_task_is_not_overdue(self):
        task = self.make_task()
        task.status = "in_progress"
        task.started_at = timezone.now()
        task.save()
        task.status = "done"
        task.completed_at = timezone.now()
        task.actual_hours = 2
        task.save()
        created, _ = run_scan()
        self.assertFalse(
            Notification.objects.filter(event_code=Event.TASK_OVERDUE).exists()
        )

    def test_audit_due_approaching_notifies_heads(self):
        today = timezone.localdate()
        self.entity.last_audit_date = date(today.year - 1, today.month, min(today.day, 28))
        self.entity.save(update_fields=["last_audit_date"])
        RiskAssessment.objects.create(
            entity=self.entity, impact="high", likelihood="high"
        )
        expected_due = add_months(self.entity.last_audit_date, 12)
        created, _ = run_scan(today)
        notification = Notification.objects.filter(
            event_code=Event.AUDIT_DUE_APPROACHING
        ).get()
        self.assertEqual(notification.recipient, self.head)
        self.assertEqual(notification.due_date, expected_due)
        self.assertEqual(notification.target_type, "entity")

    def test_audit_due_outside_horizon_is_silent(self):
        today = timezone.localdate()
        self.entity.last_audit_date = date(today.year - 1, today.month, min(today.day, 28))
        self.entity.save(update_fields=["last_audit_date"])
        created, _ = run_scan(today)
        self.assertFalse(
            Notification.objects.filter(event_code=Event.AUDIT_DUE_APPROACHING).exists()
        )

    def test_command_notifications_scan_smoke(self):
        buffer = StringIO()
        call_command("notifications_scan", stdout=buffer)
        self.assertIn("notifications_scan: created=", buffer.getvalue())


class FindingsWiringTests(NotificationsSetup):
    def test_send_to_auditee_notifies_entity_auditees_only(self):
        finding = self.create_approved_finding()
        _login(self.client, "planner")
        # التنبيه (بريد لا يُتراجع عنه) يُسجَّل بعد تثبيت المعاملة (ع-01).
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("findings:finding_send_to_auditee", args=[finding.pk])
            )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Notification.objects.filter(
                event_code=Event.RESPONSE_STARTED, recipient=self.auditee
            ).exists()
        )
        self.assertFalse(
            Notification.objects.filter(recipient=self.other_auditee).exists()
        )
        self.assertEqual(len(mail.outbox), 1)

    def test_critical_finding_approval_notifies_heads(self):
        finding = self.create_approved_finding(
            likelihood=Likelihood.CONFIRMED, impact=Impact.SEVERE
        )
        finding.status = Status.DRAFT
        finding.approved_by = None
        finding.approved_at = None
        finding.submitted_at = None
        finding.submitted_by = None
        finding.return_reason = "إعادة للاختبار."
        finding.save()
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_submit", args=[finding.pk]))
        _login(self.client, "planner")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Notification.objects.filter(
                event_code=Event.CRITICAL_FINDING_ALERT, recipient=self.head
            ).exists()
        )
        self.assertEqual(len(mail.outbox), 1)

    def test_non_critical_approval_does_not_notify(self):
        finding = self.create_approved_finding()
        finding.status = Status.DRAFT
        finding.approved_by = None
        finding.approved_at = None
        finding.submitted_at = None
        finding.submitted_by = None
        finding.return_reason = "إعادة للاختبار."
        finding.save()
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_submit", args=[finding.pk]))
        _login(self.client, "planner")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            Notification.objects.filter(
                event_code=Event.CRITICAL_FINDING_ALERT
            ).exists()
        )

    def test_tolerance_breach_notifies_heads(self):
        finding = self.create_approved_finding()
        _login(self.client, "chief")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("findings:finding_tolerance", args=[finding.pk]),
                {"tolerance_breach": "on", "reason": "تجاوز حد التحمّل المؤسسي"},
            )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Notification.objects.filter(
                event_code=Event.CRITICAL_FINDING_ALERT, recipient=self.head
            ).exists()
        )


class SecurityNotifyTests(NotificationsSetup):
    def test_lockout_notifies_heads_only(self):
        target = make_user("locked_user")
        for _ in range(3):
            self.client.post(
                reverse("accounts:login"),
                {"username": "locked_user", "password": "Wrong!Password1"},
            )
        notification = Notification.objects.filter(event_code=Event.SECURITY_ALERT).get()
        self.assertEqual(notification.recipient, self.head)
        self.assertEqual(notification.target_id, str(target.id))
        self.assertEqual(len(mail.outbox), 0)

    def test_unlock_notifies_heads(self):
        target = make_user("released_user")
        target.locked_until = timezone.now() + timedelta(minutes=30)
        target.save(update_fields=["locked_until"])
        _login(self.client, "sysroot")
        response = self.client.post(reverse("accounts:admin_user_unlock", args=[target.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Notification.objects.filter(
                event_code=Event.SECURITY_ALERT, recipient=self.head
            ).exists()
        )

    def test_security_notify_division_filter(self):
        heads = notify_security(target_user=self.supervisor, reference="planner")
        self.assertEqual({n.recipient for n in heads}, {self.head})


class NotificationViewTests(NotificationsSetup):
    def _make_two(self):
        first = self.notify_finding(Event.RESPONSE_OVERDUE, self.auditee)[0]
        second = self.notify_finding(Event.TASK_OVERDUE, self.auditee)[0]
        return first, second

    def test_list_requires_login(self):
        response = self.client.get(reverse("notifications:list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_list_shows_only_own_notifications_with_counter(self):
        first, second = self._make_two()
        self.notify_finding(Event.RESPONSE_OVERDUE, self.other_auditee)
        _login(self.client, "client1")
        response = self.client.get(reverse("notifications:list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["rows"]), 2)
        self.assertEqual(response.context["unread_notifications_count"], 2)

    def test_mark_read_records_audit_and_redirects(self):
        notification = self._make_two()[0]
        _login(self.client, "client1")
        response = self.client.post(reverse("notifications:read", args=[notification.pk]))
        self.assertRedirects(
            response, reverse("notifications:list"), fetch_redirect_response=False
        )
        notification.refresh_from_db()
        self.assertTrue(notification.is_read)
        self.assertInAuditLog("notification_read", username="client1")

    def test_mark_other_recipient_notification_is_404(self):
        notification = self.notify_finding(Event.RESPONSE_OVERDUE, self.auditee)[0]
        _login(self.client, "client2")
        response = self.client.post(reverse("notifications:read", args=[notification.pk]))
        self.assertEqual(response.status_code, 404)

    def test_mark_all_read_records_audit(self):
        first, second = self._make_two()
        _login(self.client, "client1")
        response = self.client.post(reverse("notifications:read_all"))
        self.assertRedirects(
            response, reverse("notifications:list"), fetch_redirect_response=False
        )
        self.assertEqual(
            Notification.objects.filter(recipient=self.auditee, read_at__isnull=True).count(),
            0,
        )
        self.assertInAuditLog("notifications_all_read", username="client1")

    def test_default_filter_unread_and_all_filter(self):
        first, second = self._make_two()
        first.mark_read(self.auditee)
        _login(self.client, "client1")
        unread = self.client.get(reverse("notifications:list"))
        self.assertEqual(len(unread.context["rows"]), 1)
        everything = self.client.get(reverse("notifications:list"), {"show": "all"})
        self.assertEqual(len(everything.context["rows"]), 2)

    def test_list_renders_in_arabic_without_prefix(self):
        self._make_two()
        _login(self.client, "client1")
        response = self.client.get("/notifications/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "التنبيهات")

    def test_list_renders_in_english_prefix(self):
        self._make_two()
        _login(self.client, "client1")
        response = self.client.get("/en/notifications/")
        self.assertEqual(response.status_code, 200)


class NotificationServiceUnitTests(NotificationsSetup):
    def _notification(self, target_type="", target_id=""):
        return Notification(
            event_code=Event.SECURITY_ALERT,
            recipient=self.head,
            target_type=target_type,
            target_id=target_id,
        )

    def test_reference_for_unknown_type_or_missing_target_is_empty(self):
        from apps.notifications.service import reference_for

        self.assertEqual(reference_for(self._notification()), "")
        self.assertEqual(reference_for(self._notification("finding", "")), "")
        self.assertEqual(reference_for(self._notification("unknown", "xyz")), "")
        self.assertEqual(reference_for(self._notification("finding", "00000000-0000-0000-0000-000000000000")), "")

    def test_reference_for_task_and_user(self):
        from apps.notifications.service import reference_for

        self.assertEqual(reference_for(self._notification("user", self.head.pk)), self.head.username)

    def test_base_url_prefers_setting_and_strips_trailing_slash(self):
        from django.test import override_settings

        from apps.notifications.service import base_url

        self.assertEqual(base_url(), f"https://{settings.ALLOWED_HOSTS[0]}")
        with override_settings(NOTIFICATIONS_BASE_URL="https://uas.internal/"):
            self.assertEqual(base_url(), "https://uas.internal")
        with override_settings(NOTIFICATIONS_BASE_URL="", ALLOWED_HOSTS=["*"]):
            self.assertEqual(base_url(), "https://localhost")
        with override_settings(NOTIFICATIONS_BASE_URL="", ALLOWED_HOSTS=[]):
            self.assertEqual(base_url(), "https://localhost")

    def test_target_url_unresolvable_id_is_empty(self):
        self.assertEqual(target_url(self._notification("finding", "not-a-uuid")), "")
        self.assertEqual(target_url(self._notification("unknown", "x")), "")

    def test_notify_security_narrows_to_division_heads(self):
        from apps.accounts.models import User

        User.objects.filter(pk=self.head.pk).update(division="financial_audit")
        auditor_head = make_user("sec_head2", "head")
        User.objects.filter(pk=auditor_head.pk).update(division="it_audit")
        target = make_user("sec_target", "auditor", division="financial_audit")

        created = notify_security(target_user=target, reference="SEC-1")
        recipients = {n.recipient.username for n in created}
        self.assertIn("chief", recipients)
        self.assertNotIn("sec_head2", recipients)

        created_all = notify_security(target_user=make_user("sec_target2", "auditor"))
        self.assertGreaterEqual(len(created_all), 2)
