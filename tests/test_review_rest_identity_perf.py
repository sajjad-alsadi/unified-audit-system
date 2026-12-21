"""ن-47: صلاحيات المستخدم تُقرأ مرة واحدة لكل طلب، وlast_seen_at لا يُكتب في كل طلب."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import Role
from apps.accounts.models import User
from apps.accounts.models import UserSession

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


class PermissionCacheTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def test_repeated_checks_hit_the_database_once(self):
        user = User.objects.get(pk=make_user("perm_cache", "auditor").pk)
        with self.assertNumQueries(1):
            for code in ("finding.write", "workpaper.execute", "users.manage", "finding.write"):
                user.has_permission(code)

    def test_role_change_on_the_instance_refreshes_the_cache(self):
        user = User.objects.get(pk=make_user("perm_role", "auditor").pk)
        self.assertFalse(user.has_permission("users.manage"))
        user.role = Role.objects.get(code="sysadmin")
        self.assertTrue(user.has_permission("users.manage"))


class LastSeenThrottleTests(BaseUserTestCase):
    def test_last_seen_not_rewritten_on_every_request(self):
        user = make_user("seen_user")
        enable_mfa(user)
        self.client.post(reverse("accounts:login"), {"username": "seen_user", "password": TEST_PASSWORD})
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        stamp = timezone.now() - timedelta(seconds=5)
        UserSession.objects.filter(user=user, invalidated_reason="").update(last_seen_at=stamp)
        self.client.get(reverse("accounts:profile"))
        self.assertEqual(UserSession.objects.get(user=user, invalidated_reason="").last_seen_at, stamp)
