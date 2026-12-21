import ipaddress
from datetime import timedelta

from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, resolve_url
from django.urls import Resolver404, resolve
from django.utils import timezone
from django.utils import translation
from django.utils.cache import add_never_cache_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _

from apps.accounts.models import UserSession
from apps.auditlog.service import record

ALLOWED_PREFIXES_WHEN_PENDING = (
    "/login",
    "/mfa/setup",
    "/mfa/recovery-codes",
    "/logout",
    "/password/reset",
)
ALLOWED_PREFIXES_WHEN_MUST_CHANGE = (
    "/password/force-change",
    "/logout",
)


# صفحات المصادقة لا تصلح وجهةً لما بعد الدخول (حلقات تحويل أو صفحات وسيطة)
NEXT_EXCLUDED_VIEWS = {
    "login",
    "login_totp",
    "login_recovery",
    "logout",
    "mfa_setup",
    "force_change_password",
    "forgot_password",
    "password_reset",
    "session_keepalive",
}


def safe_next_url(request, candidate):
    """وجهة ما بعد الدخول: مسار نسبي داخلي موجود وليس من مسارات المصادقة، وإلا نص فارغ.

    تحقق المضيف والمخطط (يرفض //host و\\host وjavascript:) ثم المسار نفسه: لا عناوين مطلقة ولو لنفس المضيف.
    """

    if not candidate or not isinstance(candidate, str):
        return ""
    if not url_has_allowed_host_and_scheme(candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return ""
    parts = urlsplit(candidate)
    if parts.scheme or parts.netloc or not parts.path.startswith("/"):
        return ""
    try:
        match = resolve(parts.path)
    except Resolver404:
        return ""
    if match.app_name == "accounts" and match.url_name in NEXT_EXCLUDED_VIEWS:
        return ""
    return candidate


def session_ended_response(request, text):
    """يُنهي الطلب بعد فقد الجلسة: الرسالة تُعرض مرة واحدة على صفحة الدخول، والوجهة تُحفظ لتنقل GET فقط.

    طلبات HTMX وfetch لا تتبع تحويل 302 (فتستهلك الرسالة أو تُدرج صفحة الدخول داخل جزء)، فتُجاب
    بـHX-Redirect أو 401 ويُترك التنقل الفعلي يعرض الرسالة.
    """

    messages.info(request, text)
    if request.headers.get("HX-Request"):
        response = HttpResponse()
        target = resolve_url(settings.LOGIN_URL)
        if request.headers.get("HX-Boosted") and request.method in ("GET", "HEAD"):
            # التنقل المعزَّز وجهته صفحة كاملة: تُحفظ كما في التنقل العادي (الجزئيات كالمرشحات بلا وجهة)
            next_url = safe_next_url(request, request.get_full_path())
            if next_url:
                target = redirect_to_login(next_url).url
        response["HX-Redirect"] = target
        return response
    if "application/json" in request.headers.get("Accept", ""):
        return JsonResponse({"authenticated": False}, status=401)
    if request.method in ("GET", "HEAD"):
        next_url = safe_next_url(request, request.get_full_path())
        if next_url:
            return redirect_to_login(next_url)
    return redirect("accounts:login")


def _path_without_language_prefix(path):
    """يشيل بادئة اللغة غير الافتراضية (/en/) حتى تطابق بوابات الوسيط المسارَين ar/en."""

    for code, _label in settings.LANGUAGES:
        if code == settings.LANGUAGE_CODE:
            continue
        prefix = f"/{code}"
        if path == prefix:
            return "/"
        if path.startswith(prefix + "/"):
            return path[len(prefix):]
    return path


def client_ip(request):
    remote = request.META.get("REMOTE_ADDR")
    if not remote:
        return remote
    try:
        addr = ipaddress.ip_address(remote)
    except ValueError:
        return remote
    if any(addr in network for network in settings.TRUSTED_PROXIES):
        forwarded = request.META.get("HTTP_X_REAL_IP", "").strip()
        if forwarded:
            try:
                ipaddress.ip_address(forwarded)
                return forwarded
            except ValueError:
                pass
    return remote


class SessionPolicyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            key = request.session.session_key or ""
            session_row = UserSession.objects.filter(session_key=key, invalidated_reason="").first()
            if session_row is None:
                logout(request)
                return session_ended_response(request, _("انتهت جلستك؛ سجّل الدخول من جديد."))
            if timezone.now() - session_row.created_at > timedelta(hours=settings.ABSOLUTE_SESSION_HOURS):
                # مدة مطلقة للجلسة (ن-10): النشاط المستمر لا يمدّها بلا حد
                with transaction.atomic():
                    UserSession.invalidate_user_sessions(user, UserSession.REASON_MAX_AGE)
                    record(
                        "session_invalidated",
                        actor=user,
                        ip=client_ip(request),
                        reason=UserSession.REASON_MAX_AGE,
                    )
                request.session.flush()
                return session_ended_response(request, _("انتهت جلستك؛ سجّل الدخول من جديد."))
            idle_limit = settings.IDLE_SESSION_MINUTES * 60
            if (timezone.now() - session_row.last_seen_at).total_seconds() > idle_limit:
                with transaction.atomic():
                    UserSession.invalidate_user_sessions(user, UserSession.REASON_IDLE_TIMEOUT)
                    record(
                        "session_invalidated",
                        actor=user,
                        ip=client_ip(request),
                        reason=UserSession.REASON_IDLE_TIMEOUT,
                    )
                request.session.flush()
                return session_ended_response(request, _("انتهت جلستك بسبب الخمول، سجّل الدخول من جديد."))
            # كتابة last_seen_at مرة كل دقيقة على الأكثر لا في كل طلب (ن-47)؛ دقة مهلة الخمول (15 دقيقة) تبقى ضمن دقيقة
            if (timezone.now() - session_row.last_seen_at).total_seconds() >= settings.SESSION_LAST_SEEN_WRITE_SECONDS:
                session_row.last_seen_at = timezone.now()
                session_row.save(update_fields=["last_seen_at"])

            path = _path_without_language_prefix(request.path)
            if not user.mfa_enabled:
                if not path.startswith(ALLOWED_PREFIXES_WHEN_PENDING):
                    return redirect("accounts:mfa_setup")
            elif user.must_change_password and not path.startswith(ALLOWED_PREFIXES_WHEN_MUST_CHANGE):
                return redirect("accounts:force_change_password")
        return self.get_response(request)


class LocaleResetMiddleware:
    """يعيد لغة الخيط إلى الافتراضي بعد كل طلب.

    يفعّل LocaleMiddleware لغة الطلب (مثل /en/) دون استعادتها، فتبقى لغة
    الخيط الإنجليزية بعد الطلب وتتسرب إلى reverse() في الطلبات اللاحقة
    وإلى المهام الخلفية التي تعمل على نفس خيط العامل.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            return self.get_response(request)
        finally:
            translation.activate(settings.LANGUAGE_CODE)


class NoStoreMiddleware:
    """J-C: لا تُخزَّن أي استجابة ديناميكية (no-store, private).

    شاملٌ لا مشروطٌ بالمصادقة عمداً: صفحتا إعداد MFA ورموز الاسترداد تحملان سراً وتُخدمان لمستخدم
    «معلَّق» غير مصادَق بعد، ويفشل هذا الوسيط مغلقاً لأي صفحة تُضاف لاحقاً. موضعه بعد WhiteNoise فلا
    تتأثر الملفات الثابتة.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if "no-store" not in response.headers.get("Cache-Control", ""):  # قرار العرض الصريح (_sensitive_page) يبقى كما هو
            add_never_cache_headers(response)
        return response


class ContentSecurityPolicyMiddleware:
    """سياسة CSP لكل استجابة ديناميكية (م-08).

    لا 'unsafe-inline' ولا 'unsafe-eval': السكربت المضمّن الوحيد (تهيئة السمة في base.html وbase_auth.html)
    ونمط مؤشر htmx المضمّن مسموحان بالـ hash في الإعدادات، فأي سكربت مُحقَن يُرفض. الاستجابة التي تضع
    سياستها الخاصة (مثل معاينة المستندات) تبقى كما هي.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self.policy = build_csp_header()

    def __call__(self, request):
        response = self.get_response(request)
        if "Content-Security-Policy" not in response.headers:
            response.headers["Content-Security-Policy"] = self.policy
        return response


def build_csp_header() -> str:
    scripts = " ".join(f"'{h}'" for h in settings.CSP_SCRIPT_HASHES)
    styles = " ".join(f"'{h}'" for h in settings.CSP_STYLE_HASHES)
    return "; ".join(
        [
            "default-src 'self'",
            f"script-src 'self' {scripts}".strip(),
            f"style-src 'self' {styles}".strip(),
            "img-src 'self' data:",
            "font-src 'self'",
            "connect-src 'self'",
            "frame-src 'self'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        ]
    )
