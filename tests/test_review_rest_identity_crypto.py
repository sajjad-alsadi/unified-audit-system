"""سر TOTP المشفّر مربوط بالمستخدم (بيانات مرتبطة) ويحمل بايت إصدار ومعرّف مفتاح للتدوير، والصيغة القديمة تبقى مقروءة (ن-06)."""
import importlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.test import override_settings

from apps.accounts import crypto
from apps.accounts.models import User

from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user


def _legacy_encrypt(plaintext: str) -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(settings.FIELD_ENCRYPTION_KEY_BYTES).encrypt(nonce, plaintext.encode(), None)


class FieldCryptoTests(BaseUserTestCase):
    def test_blob_carries_version_and_key_id(self):
        blob = crypto.encrypt_secret("s3cret", context="ctx")
        self.assertEqual(blob[0], crypto.FORMAT_V1)
        self.assertEqual(blob[1], settings.FIELD_ENCRYPTION_KEY_ID)
        self.assertEqual(crypto.decrypt_secret(blob, context="ctx"), "s3cret")

    def test_context_mismatch_is_rejected(self):
        blob = crypto.encrypt_secret("s3cret", context="user-a")
        with self.assertRaises(InvalidTag):
            crypto.decrypt_secret(blob, context="user-b")

    def test_legacy_blob_still_readable(self):
        self.assertEqual(crypto.decrypt_secret(_legacy_encrypt("old-value")), "old-value")

    def test_previous_key_still_decrypts_after_rotation(self):
        old_key = settings.FIELD_ENCRYPTION_KEY_BYTES
        blob = crypto.encrypt_secret("rotated", context="c")
        new_key = bytes(range(32))
        with override_settings(
            FIELD_ENCRYPTION_KEY_ID=2,
            FIELD_ENCRYPTION_KEY_BYTES=new_key,
            FIELD_ENCRYPTION_KEYRING={1: old_key, 2: new_key},
        ):
            self.assertEqual(crypto.decrypt_secret(blob, context="c"), "rotated")
            self.assertEqual(crypto.encrypt_secret("x", context="c")[1], 2)


class MfaSecretBindingTests(BaseUserTestCase):
    def test_secret_copied_to_another_user_is_unreadable(self):
        alice = make_user("bind_a")
        bob = make_user("bind_b")
        enable_mfa(alice)
        enable_mfa(bob)
        User.objects.filter(pk=bob.pk).update(mfa_secret_encrypted=User.objects.get(pk=alice.pk).mfa_secret_encrypted)
        bob.refresh_from_db()
        with self.assertRaises(InvalidTag):
            bob.mfa_secret_plaintext  # noqa: B018

    def test_data_migration_rewraps_legacy_secret(self):
        user = make_user("bind_legacy")
        User.objects.filter(pk=user.pk).update(mfa_secret_encrypted=_legacy_encrypt("JBSWY3DPEHPK3PXP"))
        migration = importlib.import_module("apps.accounts.migrations.0009_rewrap_mfa_secrets")
        from django.apps import apps as global_apps

        migration.rewrap_forward(global_apps, None)
        user.refresh_from_db()
        self.assertEqual(bytes(user.mfa_secret_encrypted)[0], crypto.FORMAT_V1)
        self.assertEqual(user.mfa_secret_plaintext, "JBSWY3DPEHPK3PXP")
