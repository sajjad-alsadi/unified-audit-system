import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from django.conf import settings


def encrypt_secret(plaintext: str) -> bytes:
    nonce = os.urandom(12)
    aesgcm = AESGCM(settings.FIELD_ENCRYPTION_KEY_BYTES)
    return nonce + aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)


def decrypt_secret(blob: bytes) -> str:
    if not blob:
        return ""
    nonce, ciphertext = blob[:12], blob[12:]
    aesgcm = AESGCM(settings.FIELD_ENCRYPTION_KEY_BYTES)
    return aesgcm.decrypt(nonce, ciphertext, None).decode("utf-8")
