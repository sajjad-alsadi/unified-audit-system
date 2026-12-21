"""حد رموز الاسترداد ثلاث محاولات فعلية تُقيَّم كلها، والحظر يُسجَّل بعنوان IP (ن-04)."""
from django.urls import reverse

from apps.auditlog.models import AuditEvent

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user


class RecoveryGateTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user("gate1")
        self.codes = enable_mfa(self.user)
        self.client.post(reverse("accounts:login"), {"username": "gate1", "password": TEST_PASSWORD}, REMOTE_ADDR="10.1.2.3")

    def _post(self, code):
        return self.client.post(reverse("accounts:login_recovery"), {"code": code}, REMOTE_ADDR="10.1.2.3")

    def test_third_attempt_is_evaluated(self):
        self._post("ZZZZ-ZZZZ")
        self._post("ZZZZ-ZZZZ")
        response = self._post(self.codes[0])
        self.assertRedirects(response, reverse("core:dashboard"), fetch_redirect_response=False)

    def test_block_event_carries_ip(self):
        for _ in range(3):
            self._post("ZZZZ-ZZZZ")
        event = AuditEvent.objects.get(event_code="recovery_codes_blocked")
        self.assertEqual(event.ip_address, "10.1.2.3")
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.recovery_blocked_until)
        self.assertEqual(self.user.recovery_codes.filter(used_at__isnull=False).count(), 0)
