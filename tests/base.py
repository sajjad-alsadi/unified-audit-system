from datetime import timedelta

import pyotp
from django.test import TestCase
from django.utils import timezone
from django.utils.translation import deactivate_all

from apps.accounts.models import Division
from apps.accounts.models import RecoveryCode
from apps.accounts.models import Role
from apps.accounts.models import User

TEST_PASSWORD = "Str0ng!Passphrase#7"


def make_role(code):
    role, _ = Role.objects.get_or_create(code=code, defaults={"name_ar": code, "name_en": code})
    return role


def make_user(username, role_code="auditor", password=TEST_PASSWORD, **extra):
    if role_code == "head":
        extra.setdefault("head_title", "director")
    return User.objects.create_user(
        username=username,
        email=f"{username}@alsaqi.iq",
        full_name=username,
        password=password,
        role=make_role(role_code),
        **extra,
    )


def enable_mfa(user):
    from apps.accounts import totp as totp_service

    user.set_mfa_secret(totp_service.generate_secret())
    user.mfa_enabled_at = timezone.now()
    user.save(update_fields=["mfa_secret_encrypted", "mfa_enabled_at"])
    codes = ["ABCD-1234", "EFGH-2345", "IJKL-3456", "MNOP-4567", "QRST-5678", "UVWX-6789", "YZAB-7890", "CDEF-8901"]
    RecoveryCode.rotate_for(user, codes)
    return codes


def totp_now(user):
    """يحاكي نافذة زمن جديدة لكل تسجيل دخول اختباري بمسح أثر الرمز المستهلك سابقاً."""
    User.objects.filter(pk=user.pk).update(totp_last_timestep=None)
    return pyotp.TOTP(user.mfa_secret_plaintext).now()


def open_register():
    """يفتتح سجلي الصادر والوارد عند الصفر للسنة الجارية، فيكون أول رقم 1."""
    from apps.correspondence.models import Direction, RegisterCounter
    from apps.correspondence.numbering import today

    for direction in Direction:
        RegisterCounter.objects.create(year=today().year, direction=direction, opening_number=0)


class BaseUserTestCase(TestCase):
    def tearDown(self):
        deactivate_all()
        super().tearDown()

    def assertInAuditLog(self, event_code, username=None, result=None):
        from apps.auditlog.models import AuditEvent

        qs = AuditEvent.objects.filter(event_code=event_code)
        if username:
            qs = qs.filter(username_snapshot=username)
        if result:
            qs = qs.filter(result=result)
        self.assertTrue(qs.exists(), f"expected audit event {event_code}")
        return qs.first()


def assert_rows_locked_before_first_event(case, captured):
    """لا قفل صف ولا تعديله بعد أول حدث (ترتيب القفل في apps/correspondence/numbering.py).

    يُستثنى جدول السجل نفسه، وجلسة الويب التي تُحفظ بعد انتهاء المعاملة.
    """
    queries = [query["sql"] for query in captured.captured_queries]
    first_event = next(i for i, sql in enumerate(queries) if sql.startswith('INSERT INTO "auditlog_auditevent"'))
    late = [
        sql
        for sql in queries[first_event:]
        if (" FOR UPDATE" in sql or sql.startswith("UPDATE")) and not any(table in sql for table in ("auditlog_", "django_session"))
    ]
    case.assertEqual(late, [])
