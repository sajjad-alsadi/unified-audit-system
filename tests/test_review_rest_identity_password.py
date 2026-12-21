"""سياسة كلمة المرور (م-03، ن-10): لا إعادة للكلمة الحالية، والتشابه يشمل الاسم الكامل."""
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.accounts.models import User

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


class CurrentPasswordReuseTests(BaseUserTestCase):
    def test_validator_rejects_the_current_password(self):
        user = make_user("reuse1")
        with self.assertRaises(ValidationError) as ctx:
            validate_password(TEST_PASSWORD, user)
        self.assertIn("password_reused", [e.code for e in ctx.exception.error_list])

    def test_forced_change_cannot_keep_the_temporary_password(self):
        user = make_user("reuse2")
        enable_mfa(user)
        User.objects.filter(pk=user.pk).update(must_change_password=True)
        self.client.post(reverse("accounts:login"), {"username": "reuse2", "password": TEST_PASSWORD})
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        before = User.objects.get(pk=user.pk).password_changed_at
        response = self.client.post(
            reverse("accounts:force_change_password"),
            {"new_password1": TEST_PASSWORD, "new_password2": TEST_PASSWORD},
        )
        self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.must_change_password)
        self.assertEqual(user.password_changed_at, before)

    def test_unusable_password_does_not_block_a_new_one(self):
        user = make_user("reuse3")
        user.set_unusable_password()
        user.save()
        validate_password(TEST_PASSWORD, user)
