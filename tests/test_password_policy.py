from django.core.exceptions import ValidationError
from django.contrib.auth.password_validation import validate_password

from apps.accounts.models import PasswordHistory
from django.conf import settings

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import make_user


class PasswordPolicyTests(BaseUserTestCase):
    def test_short_password_rejected(self):
        user = make_user("u1")
        with self.assertRaises(ValidationError):
            validate_password("Sh0rt!pw", user)

    def test_missing_character_class_rejected(self):
        user = make_user("u1")
        with self.assertRaises(ValidationError):
            validate_password("abcdefghijklmnop", user)
        with self.assertRaises(ValidationError):
            validate_password("ABCDEFGHIJKLMNOP", user)
        with self.assertRaises(ValidationError):
            validate_password("123456789012345", user)

    def test_full_policy_password_accepted(self):
        user = make_user("u1")
        validate_password(TEST_PASSWORD, user)

    def test_history_reuse_rejected(self):
        user = make_user("u1")
        old_hashes = []
        for i in range(5):
            user.set_password(f"Str0ng!Pass{i}@x")
            user.save()
            old_hashes.append(user.password)
            PasswordHistory.objects.create(user=user, password_hash=old_hashes[-1])
        with self.assertRaises(ValidationError):
            validate_password(f"Str0ng!Pass1@x", user)
        validate_password(TEST_PASSWORD, user)
        self.assertEqual(settings.PASSWORD_HISTORY_DEPTH, 4)

    def test_argon2_hasher(self):
        user = make_user("u1")
        self.assertTrue(user.password.startswith("argon2"))
