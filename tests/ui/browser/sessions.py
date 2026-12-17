"""جلسات جاهزة للمتصفح: تتجاوز واجهة الدخول (حماية إعادة استخدام TOTP تمنع الدخول المتكرر).

تحاكي ما تفعله `_complete_login`: جلسة Django + سجل `UserSession` (وإلا تُلغيها SessionPolicyMiddleware).
ملاحظة: دخول جديد للمستخدم نفسه يُلغي جلساته السابقة، فتُنشأ جلسة واحدة لكل مستخدم وتُشارَك بين السياقات.
"""
from django.conf import settings
from django.test import Client

from apps.accounts.models import UserSession


def session_cookie(user, base_url):
    client = Client()
    client.force_login(user)
    key = client.session.session_key
    UserSession.objects.create(session_key=key, user=user, ip_address="127.0.0.1")
    return {"name": settings.SESSION_COOKIE_NAME, "value": key, "url": base_url}
