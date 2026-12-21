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
        # مستخدم بكلمة مختلفة: الكلمة الحالية نفسها مرفوضة الآن (م-03)
        user = make_user("u1", password="0ther!Passphrase#5")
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


class PasswordLengthMessageTests(BaseUserTestCase):
    """رسالة الحد الأدنى للطول كانت إنكليزية في الواجهة العربية (كتالوج Django لا يغطي نصها)؛ المصدر عربي ومنه تُترجَم."""

    def messages(self, lang, password):
        from django.utils import translation

        self._n = getattr(self, "_n", 0) + 1
        with translation.override(lang):
            try:
                validate_password(password, make_user(f"len_{lang}{self._n}"))
            except ValidationError as exc:
                return list(exc.messages)
        return []

    def test_arabic_message_has_no_latin_words(self):
        text = " ".join(self.messages("ar", "Sh0rt!pw"))
        self.assertIn("12", text)
        self.assertNotRegex(text, r"[A-Za-z]{3,}", f"رسالة غير مترجمة في الواجهة العربية: {text}")

    def test_english_message_is_english(self):
        text = " ".join(self.messages("en", "Sh0rt!pw"))
        self.assertIn("12", text)
        self.assertRegex(text, r"[A-Za-z]{3,}")

    def test_the_length_rule_itself_is_unchanged(self):
        # الحد 12 رمزاً: 11 مرفوضة و12 مقبولة (سياسة POL-IS02 لم تتغير)
        self.assertTrue(self.messages("ar", "Aa1!aaaaaaa"))  # 11
        self.assertFalse([m for m in self.messages("ar", "Aa1!aaaaaaaa") if "12" in m])  # 12

    def test_error_code_is_unchanged(self):
        with self.assertRaises(ValidationError) as ctx:
            validate_password("Sh0rt!pw", make_user("len_code"))
        self.assertIn("password_too_short", [e.code for e in ctx.exception.error_list])

    def test_help_text_is_localized_too(self):
        from django.contrib.auth.password_validation import password_validators_help_texts
        from django.utils import translation

        with translation.override("ar"):
            joined = " ".join(str(t) for t in password_validators_help_texts())
        self.assertNotRegex(joined, r"Your password must contain at least")
