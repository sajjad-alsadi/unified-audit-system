import ast
import glob
import os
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
                    {
                        "request_type": "create_account",
                        "target_username": "arb_new_user",
                        "reference": "REF-ARB",
                        "target_role": Role.objects.get(code="auditor").pk,
                        "target_email": "arb_new_user@alsaqi.iq",
                    },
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
            {
                "request_type": "create_account",
                "target_username": "arb_target3",
                "reference": "REF-ARB3",
                "target_role": Role.objects.get(code="auditor").pk,
                "target_email": "arb_target3@alsaqi.iq",
            },
        )
        row = AccessRequest.objects.latest("created_at")
        _login(self.client, "arb_app3")
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        _login(self.client, "arb_exe3")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))

        # ع-12: الدور والبريد من الطلب المعتمد، ولا كلمة مرور يختارها المنفّذ.
        payload = {"username": "arb_target3", "full_name": "مستخدم اختبار"}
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
    """حارس تصميمي على مستوى المستودع (ع-01، PRD B7/D4): كل استدعاء record() في apps/ يقع داخل
    transaction.atomic() (كتلة with أو مزخرف @transaction.atomic)، عدا الاستثناءات الموثقة أدناه،
    لمنع عودة نمط «تعديل بيانات ثم حدث رقابي خارج المعاملة».

    الدالة المساعدة الخاصة (اسمها يبدأ بـ «_» أو اسمها log) التي تستدعي record() خارج كتلة
    تُعامَل كأداة تسجيل: يجب أن يقع كل استدعاء لها في الملف نفسه داخل معاملة.
    """

    APPS_DIR = "apps"
    SKIP = ("/migrations/", "apps/auditlog/service.py")

    ALLOWED_OUTSIDE_ATOMIC = {
        # forgot_password: يسجّل فشل إرسال البريد الخارجي بعد إتمام معاملة إنشاء الرمز؛
        # لا يوجد تعديل بيانات ضمن هذا الاستدعاء وإرسال البريد يبقى خارج المعاملة عمداً.
        ("apps/accounts/views.py", "forgot_password", "email_send_failed"),
        # سجلات وصول للقراءة فقط (تنزيل/معاينة/تصدير) بلا تعديل بيانات يُراد ربطه بالحدث.
        ("apps/engagements/views.py", "engagement_bundle", "engagement_bundle_exported"),
        ("apps/responses/views.py", "attachment_preview", "response_attachment_previewed"),
        ("apps/responses/views.py", "attachment_download", "response_attachment_downloaded"),
        ("apps/workpapers/views.py", "evidence_download", "evidence_downloaded"),
        ("apps/workpapers/views.py", "evidence_preview", "evidence_previewed"),
        # محاولات مرفوضة تُسجَّل بنتيجة فشل ولا يصاحبها تعديل بيانات.
        ("apps/planning/views.py", "item_delete", "plan_item_delete_blocked"),
        ("apps/workpapers/views.py", "evidence_upload", "evidence_uploaded"),
    }

    @staticmethod
    def _is_atomic(expr):
        if isinstance(expr, ast.Call):
            expr = expr.func
        if isinstance(expr, ast.Attribute):
            return expr.attr == "atomic"
        return isinstance(expr, ast.Name) and expr.id == "atomic"

    def _calls_outside_atomic(self, tree, targets):
        stack = []
        found = []

        def visit(node):
            pushed = False
            if isinstance(node, (ast.With, ast.AsyncWith)):
                stack.append(any(self._is_atomic(item.context_expr) for item in node.items))
                pushed = True
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                stack.append(("fn", node.name, any(self._is_atomic(d) for d in node.decorator_list)))
                pushed = True
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
                if name in targets:
                    in_atomic = any(
                        flag is True or (isinstance(flag, tuple) and flag[2]) for flag in stack
                    )
                    fn = next((f[1] for f in reversed(stack) if isinstance(f, tuple)), "<module>")
                    event = name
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

    def _unprotected_record_calls(self):
        found = set()
        for path in sorted(glob.glob(os.path.join(self.APPS_DIR, "**", "*.py"), recursive=True)):
            path = path.replace(os.sep, "/")
            if any(part in path for part in self.SKIP):
                continue
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read())
            direct = self._calls_outside_atomic(tree, {"record"})
            helpers = {
                fn
                for fn, _event, _line in direct
                if (fn.startswith("_") and not fn.startswith("__")) or fn == "log"
            }
            for fn, event, _line in direct:
                if fn not in helpers:
                    found.add((path, fn, event))
            if helpers:
                for fn, event, _line in self._calls_outside_atomic(tree, helpers):
                    if fn not in helpers:
                        found.add((path, fn, event))
        return found

    def test_every_record_call_is_atomic_except_documented_exceptions(self):
        unexpected = self._unprotected_record_calls() - self.ALLOWED_OUTSIDE_ATOMIC
        self.assertEqual(
            unexpected,
            set(),
            "استدعاءات record() خارج transaction.atomic() غير موثقة: %s" % sorted(unexpected),
        )

    def test_allowlist_stays_honest(self):
        stale = self.ALLOWED_OUTSIDE_ATOMIC - self._unprotected_record_calls()
        self.assertEqual(
            stale,
            set(),
            "استثناءات موثقة لم تعد قائمة في الشيفرة (أُغلقت أو غُيّرت): %s" % sorted(stale),
        )
