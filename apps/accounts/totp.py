import base64
import hmac
import io
import secrets
import time

import pyotp
import qrcode
import qrcode.image.svg
from django.conf import settings


def generate_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(user) -> str:
    totp = pyotp.TOTP(user.mfa_secret_plaintext)
    return totp.provisioning_uri(name=user.email, issuer_name="نظام التدقيق الموحّد")


def format_setup_key(secret: str) -> str:
    """مفتاح الإعداد النصي لتطبيقات المصادقة: السر نفسه المشفَّر في QR بحروف كبيرة في مجموعات من أربعة لسهولة القراءة والنسخ."""
    key = (secret or "").upper()
    return " ".join(key[i : i + 4] for i in range(0, len(key), 4))


def verify_code_step(secret: str, code: str) -> int | None:
    """يتحقق من الرمز بنافذة ±خطوة ويعيد timestep المتطابق، أو None عند الفشل."""
    if not secret or not code or not code.strip().isdigit():
        return None
    totp = pyotp.TOTP(secret)
    clean = code.strip()
    current = int(time.time() // totp.interval)
    for step in (current, current + 1, current - 1):
        if hmac.compare_digest(str(totp.at(step * totp.interval)), clean):
            return step
    return None



def qr_svg_data_uri(uri: str) -> str:
    img = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=12)
    buffer = io.BytesIO()
    img.save(buffer)
    return "data:image/svg+xml;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def new_recovery_codes(count: int | None = None) -> list[str]:
    total = count or settings.RECOVERY_CODES_COUNT
    codes = []
    for _ in range(total):
        left = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4))
        right = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4))
        codes.append(f"{left}-{right}")
    return codes
