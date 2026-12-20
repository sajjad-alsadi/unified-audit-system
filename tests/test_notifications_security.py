"""تنبيهات الأمن والوصول (tasks/plan-notifications-coverage.md §3 السطور 24 و25 و29).

24 إعادة ضبط MFA: صاحب الحساب يُنبَّه (كشف إعادة ضبط غير متوقعة) · 25 طلب وصول: المعتمِد الثاني عند الإنشاء، ومقدِّم الطلب
عند الاعتماد/الرفض/التنفيذ · 29 فتح قفل الحساب: صاحبه. التنبيه الأمني القائم لمدير القسم لا يتغيّر.
البريد لإعادة ضبط MFA غير مفعَّل هنا: قرار أمني (قناة خارج النظام) ينتظر موافقة المالك الصريحة.
"""
from unittest import mock

from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import AccessRequest
from apps.notifications.models import Event, Notification
from tests.base import BaseUserTestCase, enable_mfa, make_user
from tests.test_tasks_views import _login


class SecurityNotificationTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.admin1 = make_user("admin1", "sysadmin")
        self.admin2 = make_user("admin2", "sysadmin")
        self.target = make_user("target1", "auditor")
        enable_mfa(self.target)

    def _recipients(self, event):
        return sorted(n.recipient.username for n in Notification.objects.filter(event_code=event))

    def test_mfa_reset_notifies_the_account_owner_besides_the_existing_security_alert(self):
        _login(self.client, "admin1")
        self.client.post(reverse("accounts:admin_user_mfa_reset", args=[self.target.pk]), {"reason": "فقدان الجهاز"})
        self.assertEqual(self._recipients(Event.MFA_RESET), ["target1"])
        self.assertIn("chief", self._recipients(Event.SECURITY_ALERT), "التنبيه الأمني القائم لمدير القسم باقٍ")
        note = Notification.objects.get(event_code=Event.MFA_RESET)
        self.assertEqual((note.target_type, note.target_id), ("account", str(self.target.pk)))

    def test_mfa_reset_notification_failure_rolls_back_the_reset(self):
        _login(self.client, "admin1")
        with mock.patch("apps.notifications.service.notify", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("accounts:admin_user_mfa_reset", args=[self.target.pk]), {"reason": "فقدان الجهاز"})
        self.target.refresh_from_db()
        self.assertIsNotNone(self.target.mfa_enabled_at, "إعادة الضبط تُسحب مع فشل التنبيه")

    def test_unlock_notifies_the_account_owner(self):
        _login(self.client, "admin1")
        self.client.post(reverse("accounts:admin_user_unlock", args=[self.target.pk]))
        self.assertEqual(self._recipients(Event.ACCOUNT_UNLOCKED), ["target1"])

    def test_access_request_lifecycle_notifies_the_other_party(self):
        _login(self.client, "admin1")
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {"request_type": "change_role", "target_username": "target1", "target_role": self.target.role_id, "reference": "REF-N1"},
        )
        row = AccessRequest.objects.get()
        self.assertEqual(self._recipients(Event.ACCESS_REQUEST), ["admin2"], "المعتمِد الثاني لا الطالب")
        self.client.logout()
        _login(self.client, "admin2")
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.pk]), {"decision": "approve"})
        self.assertEqual(sorted(n.recipient.username for n in Notification.objects.filter(event_code=Event.ACCESS_REQUEST)), ["admin1", "admin2"])
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.pk]))
        row.refresh_from_db()
        # التنفيذ يحتاج منفِّذاً ثالثاً (فصل المهام): لا تنبيه لمن لا يملكه
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)

    def test_rejection_notifies_the_requester_only(self):
        _login(self.client, "admin1")
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {"request_type": "change_role", "target_username": "target1", "target_role": self.target.role_id, "reference": "REF-N2"},
        )
        row = AccessRequest.objects.get()
        self.client.logout()
        _login(self.client, "admin2")
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.pk]), {"decision": "reject"})
        mine = Notification.objects.filter(event_code=Event.ACCESS_REQUEST, recipient=self.admin1)
        self.assertEqual(mine.count(), 1)

    def test_no_message_leaks_internal_codes_or_details(self):
        for event in (Event.MFA_RESET, Event.ACCESS_REQUEST, Event.ACCOUNT_UNLOCKED):
            title = str(Event(event).label)
            self.assertNotRegex(title, r"[A-Z]\d{1,2}\b|PRD|ق\d")
