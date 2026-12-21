"""إعادة تغليف أسرار TOTP القائمة بصيغة الإصدار الأول المربوطة بالمستخدم (ن-06).

تُفكّ كل كتلة بالصيغة القديمة (بلا بيانات مرتبطة) وتُشفَّر من جديد بترويسة الإصدار ومعرّف المفتاح
وسياق المستخدم؛ الكتل المغلّفة سلفاً تُترك. العكس يعيدها إلى الصيغة القديمة فلا يضيع سر.
"""
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.db import migrations

from apps.accounts.crypto import decrypt_secret, encrypt_secret, is_current_format, mfa_context


def rewrap_forward(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    for user in User.objects.exclude(mfa_secret_encrypted=None).only("pk", "mfa_secret_encrypted").iterator():
        blob = bytes(user.mfa_secret_encrypted)
        context = mfa_context(user.pk)
        if not blob or is_current_format(blob, context):
            continue
        plaintext = decrypt_secret(blob)
        User.objects.filter(pk=user.pk).update(mfa_secret_encrypted=encrypt_secret(plaintext, context))


def rewrap_backward(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    for user in User.objects.exclude(mfa_secret_encrypted=None).only("pk", "mfa_secret_encrypted").iterator():
        blob = bytes(user.mfa_secret_encrypted)
        context = mfa_context(user.pk)
        if not blob or not is_current_format(blob, context):
            continue
        plaintext = decrypt_secret(blob, context, allow_legacy=False).encode("utf-8")
        nonce = os.urandom(12)
        legacy = nonce + AESGCM(settings.FIELD_ENCRYPTION_KEY_BYTES).encrypt(nonce, plaintext, None)
        User.objects.filter(pk=user.pk).update(mfa_secret_encrypted=legacy)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0008_accessrequest_create_account_spec"),
    ]

    operations = [
        migrations.RunPython(rewrap_forward, rewrap_backward),
    ]
