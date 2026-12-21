"""تشفير الحقول الحساسة (AES-256-GCM).

صيغة الإصدار الأول (ن-06): بايت الصيغة، ثم بايت معرّف المفتاح، ثم nonce (12)، ثم النص المشفّر مع الوسم.
الترويسة وسياق الحقل (مثل معرّف المستخدم) يدخلان بيانات مرتبطة (AAD)، فلا تُفكّ كتلة نُسخت إلى صف آخر،
ومعرّف المفتاح يتيح تدوير المفتاح مع بقاء الكتل القديمة مقروءة عبر حلقة المفاتيح FIELD_ENCRYPTION_KEYRING.
الصيغة القديمة (nonce + نص مشفّر بلا AAD) تبقى مقروءة بالمفتاح الحالي ما لم يُمنع ذلك صراحة.
"""
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

FORMAT_V1 = 1
_NONCE = 12
_TAG = 16


def _keyring() -> dict:
    ring = dict(getattr(settings, "FIELD_ENCRYPTION_KEYRING", None) or {})
    ring.setdefault(settings.FIELD_ENCRYPTION_KEY_ID, settings.FIELD_ENCRYPTION_KEY_BYTES)
    return ring


def _aad(header: bytes, context: str) -> bytes:
    return header + b"|" + context.encode("utf-8")


def encrypt_secret(plaintext: str, context: str = "") -> bytes:
    key_id = settings.FIELD_ENCRYPTION_KEY_ID
    header = bytes([FORMAT_V1, key_id])
    nonce = os.urandom(_NONCE)
    aesgcm = AESGCM(_keyring()[key_id])
    return header + nonce + aesgcm.encrypt(nonce, plaintext.encode("utf-8"), _aad(header, context))


def decrypt_secret(blob: bytes, context: str = "", *, allow_legacy: bool = True) -> str:
    if not blob:
        return ""
    blob = bytes(blob)
    ring = _keyring()
    if len(blob) >= 2 + _NONCE + _TAG and blob[0] == FORMAT_V1 and blob[1] in ring:
        header, nonce, ciphertext = blob[:2], blob[2 : 2 + _NONCE], blob[2 + _NONCE :]
        try:
            return AESGCM(ring[blob[1]]).decrypt(nonce, ciphertext, _aad(header, context)).decode("utf-8")
        except InvalidTag:
            if not allow_legacy:
                raise
            # قد تكون كتلة قديمة يصادف أول بايتين فيها ترويسة الإصدار؛ الوسم يحسم ذلك أدناه
    if not allow_legacy:
        raise InvalidTag()
    nonce, ciphertext = blob[:_NONCE], blob[_NONCE:]
    return AESGCM(settings.FIELD_ENCRYPTION_KEY_BYTES).decrypt(nonce, ciphertext, None).decode("utf-8")


def is_current_format(blob: bytes, context: str = "") -> bool:
    try:
        decrypt_secret(blob, context, allow_legacy=False)
    except (InvalidTag, ValueError):
        return False
    return True


def mfa_context(user_pk) -> str:
    return f"accounts.User.mfa_secret:{user_pk}"
