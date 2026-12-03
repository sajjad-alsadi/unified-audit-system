from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts.models import Role
from apps.accounts.models import User

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase


class SeedTests(BaseUserTestCase):
    def test_seed_roles_idempotent(self):
        call_command("seed_roles", stdout=StringIO())
        call_command("seed_roles", stdout=StringIO())
        self.assertEqual(Role.objects.count(), 6)

    def test_seed_first_admin_once_only(self):
        call_command("seed_roles", stdout=StringIO())
        import os

        os.environ["FIRST_ADMIN_USERNAME"] = "chief"
        os.environ["FIRST_ADMIN_EMAIL"] = "chief@alsaqi.iq"
        os.environ["FIRST_ADMIN_FULL_NAME"] = "رئيس القسم"
        os.environ["FIRST_ADMIN_PASSWORD"] = TEST_PASSWORD
        try:
            call_command("seed_first_admin", stdout=StringIO())
            user = User.objects.get(username="chief")
            self.assertEqual(user.role.code, "head")
            self.assertTrue(user.must_change_password)
            with self.assertRaises(CommandError):
                call_command("seed_first_admin", stdout=StringIO())
        finally:
            for key in list(os.environ):
                if key.startswith("FIRST_ADMIN_"):
                    os.environ.pop(key)
