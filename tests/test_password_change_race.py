import threading
from unittest import mock, skipUnless

from django.contrib.sessions.backends.db import SessionStore
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import RequestFactory, TransactionTestCase
from django.urls import reverse

from apps.accounts.models import PasswordHistory
from apps.accounts.models import User
from apps.accounts.views import _apply_password_change

from tests.base import make_user


@skipUnless(
    connection.vendor == "postgresql",
    "اختبار تزامن تغيير كلمة المرور يتطلب PostgreSQL حقيقية",
)
class PasswordChangeRaceTests(TransactionTestCase):
    def test_same_old_password_cannot_be_changed_twice_concurrently(self):
        user = make_user("password_change_race")
        user_id = user.pk
        passwords = ("W1nn3r!Secure#Pass", "L0s3r!Secure#Pass")
        results = {}
        start = threading.Barrier(2)

        def attempt(index):
            try:
                connection.close()
                request = RequestFactory().post(reverse("accounts:password_change"))
                request.user = User.objects.get(pk=user_id)
                request.session = SessionStore()
                start.wait(10)
                _apply_password_change(request, request.user, passwords[index], forced=False)
                results[index] = "success"
            except ValidationError:
                results[index] = "rejected"
            except Exception as exc:
                results[index] = f"error: {exc}"
            finally:
                connection.close()

        with (
            mock.patch("apps.accounts.views.messages.success"),
            mock.patch("apps.accounts.views._send_password_changed_email"),
        ):
            threads = [threading.Thread(target=attempt, args=(index,)) for index in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(45)

        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(sorted(results.values()), ["rejected", "success"], results)
        self.assertEqual(PasswordHistory.objects.filter(user_id=user_id).count(), 1)
        user.refresh_from_db()
        self.assertEqual(sum(user.check_password(password) for password in passwords), 1)
