import threading
import time
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection
from django.test import Client, TransactionTestCase
from django.urls import reverse

from apps.accounts.models import User

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user


class MfaCounterUsesLockedRowTests(BaseUserTestCase):
    """قرار العداد يُبنى على قيمة الصف المقفل في قاعدة البيانات، لا على كائن مستخدم قديم."""

    def test_mfa_setup_increments_from_db_value_not_stale_object(self):
        user = make_user("counter_stale", "auditor")
        self.client.post(reverse("accounts:login"), {"username": "counter_stale", "password": TEST_PASSWORD})
        stale = User.objects.get(pk=user.pk)
        User.objects.filter(pk=user.pk).update(totp_failed_count=1)
        with patch("apps.accounts.views._pending_user", return_value=stale):
            self.client.post(reverse("accounts:mfa_setup"), {"code": "000000"})
        user.refresh_from_db()
        self.assertEqual(user.totp_failed_count, 2)

    def test_login_totp_increments_from_db_value_not_stale_object(self):
        user = make_user("totp_stale", "auditor")
        enable_mfa(user)
        self.client.post(reverse("accounts:login"), {"username": "totp_stale", "password": TEST_PASSWORD})
        stale = User.objects.get(pk=user.pk)
        User.objects.filter(pk=user.pk).update(totp_failed_count=1)
        with patch("apps.accounts.views._pending_user", return_value=stale):
            self.client.post(reverse("accounts:login_totp"), {"code": "000000"})
        user.refresh_from_db()
        self.assertEqual(user.totp_failed_count, 2)


def _slow_verify(*args, **kwargs):
    time.sleep(0.4)
    return None


@skipUnless(
    connection.vendor == "postgresql",
    "اختبار التزامن الحقيقي يتطلب PostgreSQL (قفل صف المستخدم) — يُشغَّل في CI؛ "
    "وسلوك العداد التسلسلي مغطى على SQLite باختبارات القيمة المقفلة أعلاه",
)
class MfaCounterConcurrencyTests(TransactionTestCase):
    """محاولتان فاشلتان متزامنتان: يجب أن تُحسب الزيادتان دون فقد (لا تجاوز حد المحاولات)."""

    def _run_two_concurrent_failures(self, setup_flow):
        make_user("race_mfa_user", "auditor")
        if not setup_flow:
            enable_mfa(User.objects.get(username="race_mfa_user"))
        results = []
        barrier = threading.Barrier(2)

        def attempt():
            try:
                client = Client()
                client.post(
                    reverse("accounts:login"),
                    {"username": "race_mfa_user", "password": TEST_PASSWORD},
                )
                barrier.wait(10)
                if setup_flow:
                    client.post(reverse("accounts:mfa_setup"), {"code": "000000"})
                else:
                    client.post(reverse("accounts:login_totp"), {"code": "000000"})
                results.append("ok")
            except Exception as exc:
                results.append("error: %s" % exc)
            finally:
                connection.close()

        with patch("apps.accounts.totp.verify_code_step", side_effect=_slow_verify):
            threads = [threading.Thread(target=attempt) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)

        user = User.objects.get(username="race_mfa_user")
        user.refresh_from_db()
        return user, results

    def test_mfa_setup_concurrent_failures_do_not_lose_increments(self):
        user, results = self._run_two_concurrent_failures(setup_flow=True)
        self.assertEqual(results, ["ok", "ok"], results)
        self.assertEqual(user.totp_failed_count, 2)
        self.assertFalse(user.is_totp_blocked())

    def test_login_totp_concurrent_failures_do_not_lose_increments(self):
        user, results = self._run_two_concurrent_failures(setup_flow=False)
        self.assertEqual(results, ["ok", "ok"], results)
        self.assertEqual(user.totp_failed_count, 2)
        self.assertFalse(user.is_totp_blocked())
