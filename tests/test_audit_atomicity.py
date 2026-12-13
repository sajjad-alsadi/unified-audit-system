import ast
import secrets
from datetime import timedelta
from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import AccessRequest
from apps.accounts.models import PasswordHistory
from apps.accounts.models import PasswordResetToken
from apps.accounts.models import Role
from apps.accounts.models import User
from apps.accounts.models import hash_reset_token
from apps.auditlog.models import AuditEvent

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


AUDIT_FAILURE_MESSAGE = "audit service unavailable"


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


def _record_fails_for(target_event):
    real_record = None
    from apps.auditlog.service import record as real

    real_record = real

    def side_effect(event_code, *args, **kwargs):
        if event_code == target_event:
            raise RuntimeError(AUDIT_FAILURE_MESSAGE)
        return real_record(event_code, *args, **kwargs)

    return side_effect


class AuditRollbackTests(BaseUserTestCase):
    """فشل كتابة حدث التدقيق يتراجع عن العملية الأصلية بالكامل (لا تعديل جزئي)."""

    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def test_access_request_creation_rolls_back_when_audit_fails(self):
        make_user("arb_admin", "sysadmin")
        _login(self.client, "arb_admin")
        before = AccessRequest.objects.count()
        with patch("apps.accounts.views.record", side_effect=_record_fails_for("access_request_created")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("accounts:admin_access_requests"),
                    {"request_type": "create_account", "target_username": "arb_new_user", "reference": "REF-ARB"},
                )
        self.assertEqual(AccessRequest.objects.count(), before)
        self.assertFalse(AuditEvent.objects.filter(event_code="access_request_created").exists())

    def test_access_request_decide_rolls_back_when_audit_fails(self):
        requester = make_user("arb_req2", "sysadmin")
        make_user("arb_app2", "sysadmin")
        row = AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_CREATE_ACCOUNT,
            target_username="arb_target2",
            reference="REF-ARB2",
            requested_by=requester,
        )
        _login(self.client, "arb_app2")
        with patch("apps.accounts.views.record", side_effect=_record_fails_for("access_request_approved")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_PENDING)
        self.assertIsNone(row.approved_by)
        self.assertIsNone(row.approved_at)

    def test_user_create_rolls_back_when_audit_fails(self):
        make_user("arb_req3", "sysadmin")
        make_user("arb_app3", "sysadmin")
        make_user("arb_exe3", "sysadmin")
        _login(self.client, "arb_req3")
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {"request_type": "create_account", "target_username": "arb_target3", "reference": "REF-ARB3"},
        )
        row = AccessRequest.objects.latest("created_at")
        _login(self.client, "arb_app3")
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        _login(self.client, "arb_exe3")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))

        payload = {
            "username": "arb_target3",
            "email": "arb_target3@alsaqi.iq",
            "full_name": "مستخدم اختبار",
            "role": Role.objects.get(code="auditor").pk,
            "division": "",
            "temporary_password": TEST_PASSWORD,
        }
        with patch("apps.accounts.views.record", side_effect=_record_fails_for("user_created")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("accounts:admin_user_create"), payload)
        self.assertFalse(User.objects.filter(username="arb_target3").exists())
        self.assertFalse(AuditEvent.objects.filter(event_code="user_created").exists())
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)

    def test_password_reset_rolls_back_when_audit_fails(self):
        from apps.accounts.models import PasswordResetToken as Token
        from apps.accounts.models import hash_reset_token as h

        user = make_user("arb_reset_user")
        raw = secrets.token_urlsafe(32)
        Token.objects.create(
            user=user,
            token_hash=h(raw),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        old_password = user.password
        url = reverse("accounts:password_reset", args=[raw])
        self.assertEqual(self.client.get(url).status_code, 200)
        with patch("apps.accounts.views.record", side_effect=_record_fails_for("password_reset_completed")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    url,
                    {"new_password1": "N3w!Rollback#Pass", "new_password2": "N3w!Rollback#Pass"},
                )
        row = Token.objects.latest("requested_at")
        self.assertIsNone(row.used_at)
        user.refresh_from_db()
        self.assertEqual(user.password, old_password)
        self.assertEqual(PasswordHistory.objects.filter(user=user).count(), 0)

    def test_mfa_reset_rolls_back_when_audit_fails(self):
        from apps.accounts.models import RecoveryCode

        make_user("arb_mfa_admin", "sysadmin")
        target = make_user("arb_mfa_target", "auditor")
        enable_mfa(target)
        _login(self.client, "arb_mfa_admin")
        with patch("apps.accounts.views.record", side_effect=_record_fails_for("mfa_reset")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("accounts:admin_user_mfa_reset", args=[target.id]),
                    {"reason": "فقدان الجهاز الموثق"},
                )
        target.refresh_from_db()
        self.assertTrue(target.mfa_enabled)
        self.assertEqual(RecoveryCode.objects.filter(user=target, used_at__isnull=True).count(), 8)


class AuditAtomicityGuardTests(SimpleTestCase):
    """حارس تصميمي: كل استدعاء record() في apps/accounts/views.py داخل transaction.atomic()
    عدا الاستثناءات الموثقة أدناه، لمنع عودة نمط «تعديل بيانات ثم حدث رقابي خارج المعاملة»."""

    VIEW_PATH = "apps/accounts/views.py"

    ALLOWED_OUTSIDE_ATOMIC = {
        # forgot_password: يسجّل فشل إرسال البريد الخارجي بعد إتمام معاملة إنشاء الرمز؛
        # لا يوجد تعديل بيانات ضمن هذا الاستدعاء وإرسال البريد يبقى خارج المعاملة عمداً.
        ("forgot_password", "email_send_failed"),
    }

    def _unprotected_record_calls(self):
        with open(self.VIEW_PATH, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())

        def is_atomic_with(node):
            if not isinstance(node, (ast.With, ast.AsyncWith)):
                return False
            for item in node.items:
                expr = item.context_expr
                if isinstance(expr, ast.Call):
                    func = expr.func
                    if isinstance(func, ast.Attribute) and func.attr == "atomic":
                        return isinstance(func.value, ast.Name) and func.value.id == "transaction"
                    if isinstance(func, ast.Name) and func.id == "atomic":
                        return True
            return False

        stack = []
        found = []

        def visit(node):
            pushed = False
            if isinstance(node, (ast.With, ast.AsyncWith)):
                stack.append(is_atomic_with(node))
                pushed = True
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                stack.append(("fn", node.name))
                pushed = True
            if isinstance(node, ast.Call):
                func = node.func
                name = None
                if isinstance(func, ast.Name):
                    name = func.id
                elif isinstance(func, ast.Attribute):
                    name = func.attr
                if name == "record":
                    in_atomic = any(flag is True for flag in stack if not isinstance(flag, tuple))
                    fn = next((f[1] for f in reversed(stack) if isinstance(f, tuple)), "<module>")
                    event = "<dynamic>"
                    if node.args and isinstance(node.args[0], ast.Constant):
                        event = node.args[0].value
                    if not in_atomic:
                        found.append((fn, event, node.lineno))
            for child in ast.iter_child_nodes(node):
                visit(child)
            if pushed:
                stack.pop()

        visit(tree)
        return found

    def test_every_record_call_is_atomic_except_documented_exceptions(self):
        found = {(fn, event) for fn, event, _line in self._unprotected_record_calls()}
        unexpected = found - self.ALLOWED_OUTSIDE_ATOMIC
        self.assertEqual(
            unexpected,
            set(),
            "استدعاءات record() خارج transaction.atomic() غير موثقة: %s" % sorted(unexpected),
        )

    def test_allowlist_stays_honest(self):
        found = {(fn, event) for fn, event, _line in self._unprotected_record_calls()}
        stale = self.ALLOWED_OUTSIDE_ATOMIC - found
        self.assertEqual(
            stale,
            set(),
            "استثناءات موثقة لم تعد قائمة في الشيفرة (أُغلقت أو غُيّرت): %s" % sorted(stale),
        )
