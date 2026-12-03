import ipaddress

from django.contrib.auth import logout
from django.shortcuts import redirect
from django.utils import timezone

from apps.accounts.models import UserSession
from apps.auditlog.service import record
from django.conf import settings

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
                return redirect("accounts:login")
            idle_limit = settings.IDLE_SESSION_MINUTES * 60
            if (timezone.now() - session_row.last_seen_at).total_seconds() > idle_limit:
                UserSession.invalidate_user_sessions(user, UserSession.REASON_IDLE_TIMEOUT)
                request.session.flush()
                record(
                    "session_invalidated",
                    actor=user,
                    ip=client_ip(request),
                    reason=UserSession.REASON_IDLE_TIMEOUT,
                )
                return redirect("accounts:login")
            session_row.last_seen_at = timezone.now()
            session_row.save(update_fields=["last_seen_at"])

            path = request.path
            if not user.mfa_enabled:
                if not path.startswith(ALLOWED_PREFIXES_WHEN_PENDING):
                    return redirect("accounts:mfa_setup")
            elif user.must_change_password and not path.startswith(ALLOWED_PREFIXES_WHEN_MUST_CHANGE):
                return redirect("accounts:force_change_password")
        return self.get_response(request)
