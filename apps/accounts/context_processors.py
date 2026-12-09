from django.conf import settings
from django.utils import timezone


def password_expiry(request):
    """يُعلن عدد الأيام المتبقية لصلاحية كلمة المرور لعرض تنبيه داخل التطبيق."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    changed_at = user.password_changed_at
    if not changed_at:
        return {}
    days_left = settings.PASSWORD_EXPIRY_DAYS - (timezone.now() - changed_at).days
    if days_left > 7:
        return {}
    return {"password_expiry_days_left": days_left}


def session_policy(request):
    """يُعلن حدّ الجلسة الخاملة لواجهة الجافاسكربت لتنبيه المستخدم قبل انتهائها."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    return {"idle_session_minutes": settings.IDLE_SESSION_MINUTES}
