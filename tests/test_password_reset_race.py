import secrets
import threading
import time
from datetime import timedelta
from unittest import skipUnless

from django.db import connection, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from apps.accounts.models import PasswordHistory
from apps.accounts.models import PasswordResetToken
from apps.accounts.models import User
from apps.accounts.models import hash_reset_token
from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record

from tests.base import make_user


NEW_PASSWORDS = ("W1nn3r!Secure#Pass", "L0s3r!Secure#Pass")


@skipUnless(
    connection.vendor == "postgresql",
    "اختبار التزامن الحقيقي يتطلب PostgreSQL (قفل الصفوف وإعادة تقييم الشرط تحت القفل) — يُشغَّل في CI؛ "
    "أما الاستخدام التسلسلي الأحادي للرمز فيُغطى على SQLite في tests.test_password_reset",
)
class PasswordResetTokenRaceTests(TransactionTestCase):
    """طلبان متزامنان يستخدمان الرمز نفسه: واحد فقط ينجح ويُغيّر كلمة المرور."""

    def _make_token(self, user):
        raw = secrets.token_urlsafe(32)
        PasswordResetToken.objects.create(
            user=user,
            token_hash=hash_reset_token(raw),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        return raw

    def _attempt(self, raw, index, results, start):
        try:
            start.wait(10)
            with transaction.atomic():
                reset = (
                    PasswordResetToken.objects.select_for_update()
                    .filter(
                        token_hash=hash_reset_token(raw),
                        used_at__isnull=True,
                        expires_at__gt=timezone.now(),
                    )
                    .first()
                )
                if reset is None:
                    transaction.set_rollback(True)
                    results[index] = False
                    return
                target = reset.user
                if not reset.consume():
                    transaction.set_rollback(True)
                    results[index] = False
                    return
                time.sleep(0.3)
                PasswordHistory.objects.create(user=target, password_hash=target.password)
                target.set_password(NEW_PASSWORDS[index])
                target.must_change_password = False
                target.save(update_fields=["password", "password_changed_at", "must_change_password"])
                record("password_reset_completed", actor=target)
            results[index] = True
        except Exception as exc:
            results[index] = "error: %s" % exc
        finally:
            connection.close()

    def test_single_token_cannot_be_consumed_by_two_concurrent_requests(self):
        user = make_user("race_reset_user")
        raw = self._make_token(user)
        results = {}
        start = threading.Barrier(2)

        threads = [threading.Thread(target=self._attempt, args=(raw, i, results, start)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)

        self.assertEqual(sorted(str(value) for value in results.values()), ["False", "True"], results)

        row = PasswordResetToken.objects.latest("requested_at")
        row.refresh_from_db()
        self.assertIsNotNone(row.used_at)
        self.assertEqual(PasswordHistory.objects.filter(user=user).count(), 1)
        self.assertEqual(AuditEvent.objects.filter(event_code="password_reset_completed").count(), 1)

        winner = 0 if results[0] is True else 1
        user.refresh_from_db()
        self.assertTrue(user.check_password(NEW_PASSWORDS[winner]))
        self.assertFalse(user.check_password(NEW_PASSWORDS[1 - winner]))
