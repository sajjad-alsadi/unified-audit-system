"""ج-03 (جانب الحسابات): شيفرة ميتة لا يستدعيها شيء أُزيلت فلا تُوهم بمسار اعتماد أو سجل كلمات مرور بديل."""
from django.test import SimpleTestCase

from apps.accounts import forms
from apps.accounts.models import User


class AccountsDeadCodeTests(SimpleTestCase):
    def test_unused_approve_form_removed(self):
        self.assertFalse(hasattr(forms, "ApproveAccessRequestForm"))

    def test_unused_password_history_helper_removed(self):
        self.assertFalse(hasattr(User, "record_password_in_history"))
