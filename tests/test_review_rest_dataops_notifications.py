"""إصلاحات المراجعة (الجولة الباقية) — محور dataops.

ن-41: إرسال بريد التنبيهات بمهلة اتصال، وبعد تثبيت المعاملة فقط، ولا يصل إلى مستخدمين معطلين.
"""

from unittest import mock

from django.core import mail
from django.db import transaction

from apps.notifications.models import Event, Notification
from apps.notifications.service import retry_pending_emails

from tests.test_notifications import NotificationsSetup


class EmailAfterCommitTests(NotificationsSetup):
    def test_email_is_not_sent_when_transaction_rolls_back(self):
        class Boom(Exception):
            pass

        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
                    raise Boom
            except Boom:
                pass
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(Notification.objects.exists())

    def test_email_is_deferred_until_commit(self):
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
            self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(callbacks)
        for callback in callbacks:
            callback()
        self.assertEqual(len(mail.outbox), 1)


class InactiveRecipientTests(NotificationsSetup):
    def test_inactive_user_gets_no_notification_or_email(self):
        self.auditee.is_active = False
        self.auditee.save(update_fields=["is_active"])
        with self.captureOnCommitCallbacks(execute=True):
            created = self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        self.assertEqual(created, [])
        self.assertEqual(len(mail.outbox), 0)

    def test_retry_skips_recipient_deactivated_after_failure(self):
        with mock.patch("apps.notifications.service.send_mail", side_effect=OSError("down")):
            with self.captureOnCommitCallbacks(execute=True):
                self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        self.auditee.is_active = False
        self.auditee.save(update_fields=["is_active"])
        self.assertEqual(retry_pending_emails(), 0)
        self.assertEqual(len(mail.outbox), 0)


class SmtpTimeoutTests(NotificationsSetup):
    def test_connection_is_opened_with_a_timeout(self):
        with mock.patch("apps.notifications.service.get_connection", wraps=__import__(
            "django.core.mail", fromlist=["get_connection"]
        ).get_connection) as get_connection:
            with self.captureOnCommitCallbacks(execute=True):
                self.notify_finding(Event.RESPONSE_STARTED, self.auditee)
        self.assertTrue(get_connection.called)
        timeout = get_connection.call_args.kwargs.get("timeout")
        self.assertIsNotNone(timeout)
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 60)
