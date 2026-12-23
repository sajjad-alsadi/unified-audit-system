import secrets
from datetime import timedelta
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_POST

from apps.core.editor import is_editor, render_editor, saved
from apps.accounts import totp as totp_service
from apps.accounts.eligibility import inert_reason
from apps.accounts.forms import (
    INELIGIBLE_ROLE_MSG,
    AccessRequestForm,
    ForgotPasswordForm,
    HeadTitleForm,
    LoginForm,
    PasswordChangeForm,
    RecoveryCodeForm,
    SetNewPasswordForm,
    TotpForm,
    UserCreateForm,
)
from apps.accounts.middleware import client_ip, safe_next_url
from apps.accounts.models import (
    AccessRequest,
    HeadTitle,
    PasswordHistory,
    PasswordResetToken,
    Permission,
    RecoveryCode,
    Role,
    RolePermission,
    UserPermission,
    User,
    UserSession,
    hash_reset_token,
)
from apps.accounts.permissions import require_permission
from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record
from apps.core.sorting import apply_sort
from apps.notifications import service as notification_service
from apps.notifications.service import notify_security

def _sensitive_page(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
    return wrapped


GENERIC_LOGIN_ERROR = _lazy("اسم المستخدم أو كلمة المرور غير صحيح.")
GENERIC_TOTP_ERROR = _lazy("رمز المصادقة غير صحيح.")
INVALID_RECOVERY_CODE_ERROR = _lazy("رمز الاسترداد غير صحيح.")
RECOVERY_THROTTLE_ERROR = _lazy("تم تجاوز الحد المسموح لمحاولات رمز الاسترداد؛ أعد المحاولة لاحقاً.")
THROTTLE_LOGIN_ERROR = _lazy("تم تعطيل تسجيل الدخول مؤقتاً بعد محاولات متكررة؛ حاول بعد قليل.")
MISSING_RESET_REASON_MSG = _lazy("لا يمكن إعادة ضبط المصادقة الثنائية دون سبب موثّق.")
PASSWORD_CHANGE_CONFLICT_MSG = _lazy("تغيّرت كلمة المرور في طلب آخر؛ أعد المحاولة.")
NO_APPROVED_REQUEST_MSG = _lazy("لا يوجد طلب معتمد من جهة أخرى لهذا المستخدم؛ لا حساب بلا طلب موافق عليه.")
INCOMPLETE_CREATE_REQUEST_MSG = _lazy("الطلب المعتمد لا يحدد الدور والبريد الإلكتروني للحساب؛ سجّل طلباً جديداً مكتملاً.")


POST_LOGIN_NEXT = "post_login_next"


def _remember_next(request):
    """يحفظ وجهة ما بعد الدخول بعد نجاح كلمة المرور فقط، ويمسح أي وجهة قديمة إن لم تصلح."""

    safe = safe_next_url(request, request.GET.get("next", ""))
    if safe:
        request.session[POST_LOGIN_NEXT] = safe
    else:
        request.session.pop(POST_LOGIN_NEXT, None)


def _pending_user(request):
    user_id = request.session.get("pending_user_id")
    if not user_id:
        return None
    try:
        user = User.objects.get(id=user_id, is_active=True, is_deleted=False)
    except User.DoesNotExist:
        return None
    return user


def _clear_pending(request):
    request.session.pop("pending_user_id", None)


def _ip_throttled(ip) -> bool:
    if not ip:
        return False
    since = timezone.now() - timedelta(minutes=settings.LOGIN_IP_WINDOW_MINUTES)
    return (
        AuditEvent.objects.filter(
            event_code="login_failed",
            ip_address=ip,
            created_at__gte=since,
        ).count()
        >= settings.LOGIN_IP_MAX_FAILURES
    )


def _notify_account_security(target, *, detail=""):
    notify_security(target_user=target, reference=target.username, detail=detail)


def _register_failed_password(locked, *, username, ip):
    """يزيد عداد كلمة المرور الخاطئة على صف مقفل مسبقاً (select_for_update)، ويقفل الحساب عند الحد. يُعيد True إن قُفل الآن.

    يُستدعى داخل transaction.atomic قائمة، فحدث account_locked يُكتب مع التحديث نفسه.
    """

    if locked.is_locked():
        return False
    locked.failed_login_count += 1
    just_locked = False
    if locked.failed_login_count >= settings.LOCKOUT_ATTEMPTS:
        locked.locked_until = timezone.now() + timedelta(minutes=settings.LOCKOUT_MINUTES)
        locked.failed_login_count = 0
        record(
            "account_locked",
            username=username,
            ip=ip,
            result="failed",
            attempts=settings.LOCKOUT_ATTEMPTS,
        )
        _notify_account_security(locked, detail="account_locked")
        just_locked = True
    locked.save(update_fields=["failed_login_count", "locked_until"])
    return just_locked


def login_view(request):
    if request.user.is_authenticated:
        return redirect("core:dashboard")
    form = LoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        username = form.cleaned_data["username"].strip()
        password = form.cleaned_data["password"]
        ip = client_ip(request)
        if _ip_throttled(ip):
            with transaction.atomic():
                record("login_throttled", username=username, ip=ip, result="failed")
            form.add_error(None, THROTTLE_LOGIN_ERROR)
            return render(request, "accounts/login.html", {"form": form})
        user = User.objects.filter(username=username, is_deleted=False).first()
        auth_user = authenticate(request, username=username, password=password)
        if user is None or auth_user is None or not auth_user.is_active or auth_user.is_deleted:
            with transaction.atomic():
                if user is not None:
                    # العداد يُقرأ ويُحدَّث على الصف المقفل (م-04): الطلبات المتوازية لا تفقد زيادات فتتجاوز حد A7
                    _register_failed_password(User.objects.select_for_update().get(pk=user.pk), username=username, ip=ip)
                record("login_failed", username=username, ip=ip, result="failed")
            form.add_error(None, GENERIC_LOGIN_ERROR)
        else:
            if user.is_locked():
                with transaction.atomic():
                    record("login_failed", username=username, ip=ip, result="failed", reason="locked")
                form.add_error(None, GENERIC_LOGIN_ERROR)
            else:
                if user.password_expired() and not user.must_change_password:
                    user.must_change_password = True
                    user.save(update_fields=["must_change_password"])
                user.failed_login_count = 0
                user.save(update_fields=["failed_login_count"])
                request.session.cycle_key()
                request.session["pending_user_id"] = str(user.id)
                _remember_next(request)
                if not user.mfa_enabled:
                    return redirect("accounts:mfa_setup")
                return redirect("accounts:login_totp")
    return render(request, "accounts/login.html", {"form": form})


TOTP_BLOCKED_MSG = _lazy("تم تجاوز عدد محاولات رمز المصادقة؛ أعد تسجيل الدخول بعد %(minutes)s دقيقة.")


def _end_pending_after_totp_block(request):
    """قرار س6.4: بعد بلوغ حد TOTP تُمسح الحالة المعلّقة فيلزم إعادة كلمة المرور كاملة، لا الاستمرار بالتخمين بعد الحظر (م-05)."""

    _clear_pending(request)
    request.session.pop(POST_LOGIN_NEXT, None)
    messages.error(request, TOTP_BLOCKED_MSG % {"minutes": settings.TOTP_BLOCK_MINUTES})
    return redirect("accounts:login")


def login_totp(request):
    user = _pending_user(request)
    if user is None:
        return redirect("accounts:login")
    if not user.mfa_enabled:
        return redirect("accounts:mfa_setup")
    form = TotpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        ip = client_ip(request)
        blocked = False
        with transaction.atomic():
            # الحظر والعداد والإعادة كلها على الصف المقفل (م-05): لا قرار على نسخة مقروءة قبل القفل
            locked = User.objects.select_for_update().get(pk=user.pk)
            if locked.is_totp_blocked():
                record("totp_blocked", actor=locked, ip=ip, result="failed")
                blocked = True
            elif (step := totp_service.verify_code_step(locked.mfa_secret_plaintext, form.cleaned_data["code"])) is not None:
                if locked.totp_last_timestep is not None and step <= locked.totp_last_timestep:
                    record("totp_replay", actor=locked, ip=ip, result="failed")
                    form.add_error(None, GENERIC_TOTP_ERROR)
                else:
                    locked.totp_failed_count = 0
                    locked.totp_last_timestep = step
                    locked.save(update_fields=["totp_failed_count", "totp_last_timestep"])
                    return _complete_login(request, locked)
            else:
                new_count = locked.totp_failed_count + 1
                if new_count >= settings.TOTP_MAX_ATTEMPTS:
                    locked.totp_blocked_until = timezone.now() + timedelta(minutes=settings.TOTP_BLOCK_MINUTES)
                    locked.totp_failed_count = 0
                    record("totp_blocked", actor=locked, ip=ip, result="failed")
                    blocked = True
                else:
                    locked.totp_failed_count = new_count
                locked.save(update_fields=["totp_failed_count", "totp_blocked_until"])
                record("login_failed", actor=locked, ip=ip, result="failed", step="totp")
                if not blocked:
                    form.add_error(None, GENERIC_TOTP_ERROR)
                    remaining = settings.TOTP_MAX_ATTEMPTS - locked.totp_failed_count
                    if remaining > 0:
                        form.add_error(None, _("المحاولات المتبقية: %(n)s.") % {"n": remaining})
        if blocked:
            return _end_pending_after_totp_block(request)
    return render(request, "accounts/login_totp.html", {"form": form})


def login_recovery(request):
    user = _pending_user(request)
    if user is None:
        return redirect("accounts:login")
    form = RecoveryCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        ip = client_ip(request)
        raw = form.cleaned_data["code"].strip().upper()
        consumed = False
        blocked = False
        with transaction.atomic():
            # الحظر يُفحص أولاً ثم يُقيَّم الرمز ثم يُعدّ الفشل، كله على الصف المقفل (ن-04):
            # فتُقيَّم المحاولات الثلاث كلها ولا تُحجب الثالثة قبل تقييمها.
            locked = User.objects.select_for_update().get(pk=user.pk)
            if locked.recovery_blocked_until and locked.recovery_blocked_until > timezone.now():
                record("login_failed", actor=locked, ip=ip, result="failed", step="recovery_blocked")
                blocked = True
            else:
                for recovery in locked.recovery_codes.filter(used_at__isnull=True):
                    if recovery.check_and_consume(raw):
                        consumed = True
                        break
                if consumed:
                    locked.recovery_failed_count = 0
                    locked.recovery_blocked_until = None
                    locked.save(update_fields=["recovery_failed_count", "recovery_blocked_until"])
                    record("recovery_codes_used", actor=locked, ip=ip)
                else:
                    new_count = locked.recovery_failed_count + 1
                    if new_count >= settings.RECOVERY_MAX_ATTEMPTS:
                        locked.recovery_blocked_until = timezone.now() + timedelta(minutes=settings.RECOVERY_BLOCK_MINUTES)
                        locked.recovery_failed_count = 0
                        record("recovery_codes_blocked", actor=locked, ip=ip, result=AuditEvent.RESULT_FAILED)
                        blocked = True
                    else:
                        locked.recovery_failed_count = new_count
                    locked.save(update_fields=["recovery_failed_count", "recovery_blocked_until"])
                    record("login_failed", actor=locked, ip=ip, result="failed", step="recovery")
        if consumed:
            return _complete_login(request, locked)
        form.add_error(None, RECOVERY_THROTTLE_ERROR if blocked else INVALID_RECOVERY_CODE_ERROR)
    return render(request, "accounts/login_recovery.html", {"form": form})


def _complete_login(request, user):
    next_url = request.session.pop(POST_LOGIN_NEXT, "")
    with transaction.atomic():
        _clear_pending(request)
        old_key = request.session.session_key
        login(request, user)
        request.session.cycle_key()
        new_key = request.session.session_key
        UserSession.objects.create(session_key=new_key, user=user, ip_address=client_ip(request))
        UserSession.invalidate_user_sessions(user, UserSession.REASON_NEW_LOGIN, exclude_key=new_key)
        if old_key:
            UserSession.objects.filter(session_key=old_key, invalidated_reason="").update(
                invalidated_reason=UserSession.REASON_NEW_LOGIN
            )
        record("login_success", actor=user, ip=client_ip(request))
    if user.must_change_password:
        return redirect("accounts:force_change_password")
    return redirect(next_url or "core:dashboard")


@require_POST
def logout_view(request):
    was_authenticated = request.user.is_authenticated
    if was_authenticated:
        with transaction.atomic():
            UserSession.invalidate_user_sessions(request.user, UserSession.REASON_LOGOUT, exclude_key=request.session.session_key)
            record("session_invalidated", actor=request.user, ip=client_ip(request), reason="logout")
            record("logout", actor=request.user, ip=client_ip(request))
    logout(request)
    if was_authenticated:
        messages.success(request, _("تم تسجيل خروجك."))
    return redirect("accounts:login")


def mfa_setup(request):
    user = _pending_user(request)
    if user is None and request.user.is_authenticated:
        user = request.user
    if user is None:
        return redirect("accounts:login")
    if user.mfa_enabled:
        return redirect("core:dashboard")
    if request.method != "POST" or user.mfa_secret_encrypted is None:
        # سر جديد في كل زيارة حتى التأكيد (م-06): سرٌّ نسخه من عرف كلمة المرور المؤقتة يسقط بزيارة المستخدم الحقيقي،
        # ويبقى السر المعروض نفسه عند إعادة المحاولة (POST) فلا يتغير الرمز تحت يد المستخدم.
        # التدوير تحت قفل الصف نفسه الذي يأخذه التأكيد، مع إعادة فحص التفعيل: زيارة متأخرة لا تكتب فوق سرٍّ اعتُمد للتو.
        with transaction.atomic():
            locked = User.objects.select_for_update().get(pk=user.pk)
            if locked.mfa_enabled:
                return redirect("core:dashboard")
            locked.set_mfa_secret(totp_service.generate_secret())
            locked.save(update_fields=["mfa_secret_encrypted"])
        user.mfa_secret_encrypted = locked.mfa_secret_encrypted
    uri = totp_service.provisioning_uri(user)
    setup_key = totp_service.format_setup_key(user.mfa_secret_plaintext)
    form = TotpForm(request.POST or None)
    codes = None
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            locked = User.objects.select_for_update().get(pk=user.pk)
            if locked.is_totp_blocked():
                record("totp_blocked", actor=locked, ip=client_ip(request), result="failed")
                form.add_error(None, _("تم تجاوز عدد المحاولات. أعد المحاولة بعد %(minutes)s دقيقة.") % {"minutes": settings.TOTP_BLOCK_MINUTES})
                return render(
                    request,
                    "accounts/mfa_setup.html",
                    {"form": form, "qr_data_uri": totp_service.qr_svg_data_uri(uri), "setup_key": setup_key, "codes": codes},
                )
            step = totp_service.verify_code_step(locked.mfa_secret_plaintext, form.cleaned_data["code"])
            if step is not None:
                locked.mfa_enabled_at = timezone.now()
                locked.totp_failed_count = 0
                locked.totp_blocked_until = None
                locked.totp_last_timestep = step
                locked.save(update_fields=["mfa_enabled_at", "totp_failed_count", "totp_blocked_until", "totp_last_timestep"])
                plain_codes = totp_service.new_recovery_codes()
                RecoveryCode.rotate_for(locked, plain_codes)
                record("mfa_enrolled", actor=locked, ip=client_ip(request))
                record("recovery_codes_generated", actor=locked, ip=client_ip(request))
                _clear_pending(request)
                if not (request.user.is_authenticated and request.user.id == locked.id):
                    _complete_login(request, locked)  # المستخدم المصادَق مسجَّل دخوله أصلاً: نعرض الرموز له مباشرة لا نحوّله لصفحة تُخفيها
                return render(request, "accounts/recovery_codes.html", {"codes": plain_codes, "new_codes": False})
            new_count = locked.totp_failed_count + 1
            if new_count >= settings.TOTP_MAX_ATTEMPTS:
                locked.totp_blocked_until = timezone.now() + timedelta(minutes=settings.TOTP_BLOCK_MINUTES)
                locked.totp_failed_count = 0
                record("totp_blocked", actor=locked, ip=client_ip(request), result="failed")
            else:
                locked.totp_failed_count = new_count
            locked.save(update_fields=["totp_failed_count", "totp_blocked_until"])
            form.add_error(None, GENERIC_TOTP_ERROR)
            if locked.is_totp_blocked():
                form.add_error(None, _("تم تجاوز عدد المحاولات. أعد المحاولة بعد %(minutes)s دقيقة.") % {"minutes": settings.TOTP_BLOCK_MINUTES})
    return render(
        request,
        "accounts/mfa_setup.html",
        {"form": form, "qr_data_uri": totp_service.qr_svg_data_uri(uri), "setup_key": setup_key, "codes": codes},
    )


REAUTH_FAILED_MSG = _lazy("كلمة المرور الحالية أو رمز المصادقة غير صحيح.")


def mfa_recovery_codes(request):
    if not request.user.is_authenticated:
        return redirect("accounts:login")
    codes = None
    if request.method == "POST":
        ip = client_ip(request)
        password = request.POST.get("current_password", "")
        code = request.POST.get("code", "")
        failed = False
        with transaction.atomic():
            # توليد رموز الاسترداد يُبطل عامل المصادقة البديل، فيُطلب TOTP مع كلمة المرور،
            # ويُعدّ الفشل على الصف المقفل (ن-07): لا تخمين متوازٍ ولا توليد بكلمة مرور مسروقة وحدها.
            user = User.objects.select_for_update().get(pk=request.user.pk)
            if user.recovery_blocked_until and user.recovery_blocked_until > timezone.now():
                messages.error(request, _("تم تجاوز الحد المسموح للمحاولات؛ أعد المحاولة لاحقًا."))
            else:
                step = totp_service.verify_code_step(user.mfa_secret_plaintext, code) if (code and user.mfa_enabled) else None
                if step is not None and user.totp_last_timestep is not None and step <= user.totp_last_timestep:
                    step = None  # رمز مُستعمل سابقاً لا يُقبل مرتين
                if user.check_password(password) and step is not None:
                    user.recovery_failed_count = 0
                    user.recovery_blocked_until = None
                    user.totp_last_timestep = step
                    user.save(update_fields=["recovery_failed_count", "recovery_blocked_until", "totp_last_timestep"])
                    plain_codes = totp_service.new_recovery_codes()
                    RecoveryCode.rotate_for(user, plain_codes)
                    record("recovery_codes_generated", actor=user, ip=ip)
                    codes = plain_codes
                else:
                    failed = True
                    user.recovery_failed_count += 1
                    if user.recovery_failed_count >= settings.RECOVERY_MAX_ATTEMPTS:
                        user.recovery_blocked_until = timezone.now() + timedelta(minutes=settings.RECOVERY_BLOCK_MINUTES)
                        user.recovery_failed_count = 0
                        record("recovery_codes_blocked", actor=user, ip=ip, result="failed")
                    user.save(update_fields=["recovery_failed_count", "recovery_blocked_until"])
        if failed:
            messages.error(request, REAUTH_FAILED_MSG)
    return render(request, "accounts/recovery_codes.html", {"codes": codes, "new_codes": True})


@require_POST
def policy_ack(request):
    if request.user.is_authenticated:
        with transaction.atomic():
            request.user.policy_notice_version = settings.POLICY_NOTICE_VERSION
            request.user.save(update_fields=["policy_notice_version"])
            record("policy_notice_acknowledged", actor=request.user, ip=client_ip(request), version=settings.POLICY_NOTICE_VERSION)
    return redirect("core:dashboard")


def force_change_password(request):
    if not request.user.is_authenticated or not request.user.must_change_password:
        return redirect("core:dashboard")
    form = SetNewPasswordForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            _apply_password_change(request, request.user, form.cleaned_data["new_password1"], forced=True)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            _keep_current_session(request)
            return redirect("core:dashboard")
    return render(request, "accounts/force_change.html", {"form": form})


def password_change(request):
    if not request.user.is_authenticated:
        return redirect("accounts:login")
    form = PasswordChangeForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            _apply_password_change(request, request.user, form.cleaned_data["new_password1"], forced=False)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            _keep_current_session(request)
            return saved(request, redirect("accounts:profile"))
    if request.method == "POST" and form.has_error("old_password"):
        # كلمة المرور الحالية الخاطئة تُعدّ على عداد قفل الحساب نفسه (ن-07، PRD A7)؛
        # عند بلوغ الحد يُقفل الحساب وتُنهى الجلسة فلا يُخمَّن عبر جلسة مفتوحة.
        ip = client_ip(request)
        with transaction.atomic():
            locked = User.objects.select_for_update().get(pk=request.user.pk)
            just_locked = _register_failed_password(locked, username=locked.username, ip=ip)
            if just_locked:
                UserSession.invalidate_user_sessions(locked, UserSession.REASON_LOGOUT)
                record("session_invalidated", actor=locked, ip=ip, reason="account_locked")
        if just_locked:
            logout(request)
            messages.error(request, THROTTLE_LOGIN_ERROR)
            return redirect("accounts:login")
    return render_editor(request, "accounts/password_change.html", {"form": form})


def _send_password_changed_email(user_id, email, ip):
    """إشعار صاحب الحساب بتغيير كلمة مروره (PRD A19، م-10)، فيكتشف التغيير الذي لم يُجره هو.

    يُستدعى عبر on_commit فقط، أي بعد نجاح التغيير وحدث التدقيق معاً؛ لا يحمل كلمة المرور ولا رابطاً.
    """

    try:
        send_mail(
            subject=_("تغيير كلمة المرور — نظام التدقيق الموحّد"),
            message=_("تغيّرت كلمة مرور حسابك في نظام التدقيق الموحّد. إن لم تُجرِ هذا التغيير فأبلغ مدير التطبيق فوراً."),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
            fail_silently=False,
        )
    except Exception as exc:
        with transaction.atomic():
            record(
                "email_send_failed",
                actor=None,
                ip=ip,
                object_type="User",
                object_id=user_id,
                result=AuditEvent.RESULT_FAILED,
                error=exc.__class__.__name__,
            )


def _apply_password_change(request, user, new_password, forced: bool):
    old_hash = user.password
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=user.pk)
        if (not forced and locked.password != old_hash) or (forced and not locked.must_change_password):
            raise ValidationError(PASSWORD_CHANGE_CONFLICT_MSG)
        validate_password(new_password, locked)
        PasswordHistory.objects.create(user=locked, password_hash=locked.password)
        locked.set_password(new_password)
        locked.must_change_password = False
        locked.save(update_fields=["password", "password_changed_at", "must_change_password"])
        UserSession.invalidate_user_sessions(locked, UserSession.REASON_PASSWORD_CHANGE, exclude_key=request.session.session_key)
        record(
            "password_forced_change" if forced else "password_changed",
            actor=locked,
            ip=client_ip(request),
        )
        user_id, email, ip = locked.id, locked.email, client_ip(request)
        transaction.on_commit(lambda: _send_password_changed_email(user_id, email, ip))
        user.refresh_from_db()
    messages.success(request, _("تم تغيير كلمة المرور بنجاح."))


def _keep_current_session(request):
    """تبقى الجلسة التي غيّرت كلمة المرور وحدها، بمفتاح جديد؛ بلا تجديد البصمة يُسقطها Django في الطلب التالي."""
    old_key = request.session.session_key
    update_session_auth_hash(request, request.user)
    UserSession.objects.filter(session_key=old_key).update(session_key=request.session.session_key)


def _system_link(request, path: str) -> str:
    """رابط مطلق لاستعادة الحساب لا يثق بترويسة Host الحرّة (ن-01).

    الأولوية لعنوان النظام المضبوط (NOTIFICATIONS_BASE_URL). وفي غيابه يُبنى الرابط من الطلب فقط إن
    كانت ALLOWED_HOSTS قائمة صريحة بلا نجمة ولا نطاق فرعي مفتوح: عندها يرفض Django أي Host خارجها،
    فيبقى المضيف واحداً من عناوين النظام نفسها مع البروتوكول والمنفذ الفعليين (127.0.0.1:8000 مثلاً).
    """
    from apps.notifications.service import base_url

    if getattr(settings, "NOTIFICATIONS_BASE_URL", ""):
        return base_url() + path
    hosts = list(settings.ALLOWED_HOSTS)
    if hosts and not any(h == "*" or h.startswith(".") for h in hosts):
        return request.build_absolute_uri(path)
    return base_url() + path


@_sensitive_page
def forgot_password(request):
    generic = _("إن كان الحساب موجوداً فقد أُرسل رابط إعادة الضبط إلى البريد المسجل.")
    form = ForgotPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        username = form.cleaned_data["username"].strip()
        ip = client_ip(request)
        user = User.objects.filter(username=username, is_deleted=False, is_active=True).first()
        hour_ago = timezone.now() - timedelta(hours=1)
        raw_token = None
        with transaction.atomic():
            if user is not None:
                user = User.objects.select_for_update().filter(
                    pk=user.pk, is_deleted=False, is_active=True
                ).first()
            # حد A19 لكل عنوان IP يعدّ كل الطلبات ولو لأسماء غير موجودة، وحد الحساب يعدّ رموزه؛
            # وبلوغ أيٍّ منهما لا يغيّر الرد العام فلا يُستدل به على وجود الحساب (ن-01).
            by_ip = (
                AuditEvent.objects.filter(event_code="password_reset_requested", ip_address=ip, created_at__gte=hour_ago).count()
                if ip
                else 0
            )
            by_user = PasswordResetToken.objects.filter(user=user, requested_at__gte=hour_ago).count() if user else 0
            limit = settings.PASSWORD_RESET_MAX_PER_HOUR
            if by_ip >= limit or by_user >= limit:
                record("password_reset_requested", actor=None, username=username, ip=ip, result=AuditEvent.RESULT_FAILED, reason="throttled")
            elif user is None:
                record("password_reset_requested", actor=None, username=username, ip=ip)
            else:
                # رمز واحد صالح في كل وقت: الرموز السابقة غير المستعملة تُبطل
                PasswordResetToken.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
                raw_token = secrets.token_urlsafe(32)
                PasswordResetToken.objects.create(
                    user=user,
                    token_hash=hash_reset_token(raw_token),
                    requested_ip=ip,
                    expires_at=timezone.now() + timedelta(minutes=settings.PASSWORD_RESET_TOKEN_MINUTES),
                )
                record("password_reset_requested", actor=None, username=username, ip=ip)
        if raw_token is not None:
            reset_path = _system_link(request, reverse("accounts:password_reset", args=[raw_token]))
            try:
                send_mail(
                    subject=_("إعادة ضبط كلمة المرور — نظام التدقيق الموحّد"),
                    message=_("لإعادة ضبط كلمة المرور استخدم الرابط التالي مرة واحدة خلال %(minutes)s دقيقة:\n%(link)s")
                    % {"minutes": settings.PASSWORD_RESET_TOKEN_MINUTES, "link": reset_path},
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[user.email],
                    fail_silently=False,
                )
            except Exception as exc:
                record(
                    "email_send_failed",
                    actor=user,
                    ip=ip,
                    object_type="User",
                    object_id=user.id,
                    result=AuditEvent.RESULT_FAILED,
                    error=exc.__class__.__name__,
                )
    return render(request, "accounts/forgot.html", {"form": form, "done": request.method == "POST" and not form.errors, "generic": generic, "reset_minutes": settings.PASSWORD_RESET_TOKEN_MINUTES})


@_sensitive_page
def password_reset(request, token):
    reset = PasswordResetToken.objects.filter(
        token_hash=hash_reset_token(token),
        used_at__isnull=True,
        expires_at__gt=timezone.now(),
    ).first()
    if reset is None:
        return render(request, "accounts/reset_invalid.html", status=400)
    form = SetNewPasswordForm(request.POST or None, user=reset.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = User.objects.select_for_update().filter(
                pk=reset.user_id, is_deleted=False, is_active=True
            ).first()
            if user is None:
                transaction.set_rollback(True)
                return render(request, "accounts/reset_invalid.html", status=400)
            reset = (
                PasswordResetToken.objects.select_for_update()
                .filter(
                    token_hash=hash_reset_token(token),
                    user=user,
                    used_at__isnull=True,
                    expires_at__gt=timezone.now(),
                )
                .first()
            )
            if reset is None:
                transaction.set_rollback(True)
                return render(request, "accounts/reset_invalid.html", status=400)
            if not reset.consume():
                transaction.set_rollback(True)
                return render(request, "accounts/reset_invalid.html", status=400)
            PasswordResetToken.objects.filter(
                user=user, used_at__isnull=True
            ).exclude(pk=reset.pk).update(used_at=timezone.now())
            PasswordHistory.objects.create(user=user, password_hash=user.password)
            user.set_password(form.cleaned_data["new_password1"])
            user.must_change_password = False
            user.save(update_fields=["password", "password_changed_at", "must_change_password"])
            UserSession.invalidate_user_sessions(user, UserSession.REASON_PASSWORD_CHANGE)
            record("password_reset_completed", actor=user, ip=client_ip(request))
            user_id, email, ip = user.id, user.email, client_ip(request)
            transaction.on_commit(lambda: _send_password_changed_email(user_id, email, ip))
        messages.success(request, _("تم ضبط كلمة المرور. يمكنك الدخول الآن."))
        return redirect("accounts:login")
    return render(request, "accounts/reset.html", {"form": form})


def profile(request):
    if not request.user.is_authenticated:
        return redirect("accounts:login")
    from apps.notifications.models import Event, NotificationPreference

    preference = NotificationPreference.objects.filter(user=request.user).first()
    return render(
        request,
        "accounts/profile.html",
        {
            "notification_events": Event.choices,
            "disabled_events": preference.disabled_events if preference else [],
        },
    )


def session_keepalive(request):
    if not request.user.is_authenticated:
        return JsonResponse({"authenticated": False}, status=401)
    return JsonResponse({"authenticated": True, "idle_minutes": settings.IDLE_SESSION_MINUTES})


USER_SORTS = {"username": "username", "name": "full_name"}


@require_permission("users.manage")
def admin_users(request):
    users = User.objects.filter(is_deleted=False).select_related("role")
    users = apply_sort(request, users, USER_SORTS, ("username",))
    return render(request, "accounts/admin_users.html", {"users": users, "head_titles": HeadTitle.choices})


def _send_account_activation_email(user_id, email, link, ip):
    """يرسل رابط تعيين كلمة المرور لمرة واحدة إلى البريد المعتمد في الطلب (PRD A13).

    لا تتضمن الرسالة اسم المستخدم: يسلّمه المنفّذ بقناة أخرى، فلا تجتمع بيانات الدخول في قناة واحدة.
    تُستدعى عبر on_commit فقط، أي بعد نجاح إنشاء الحساب وحدث التدقيق معاً.
    """

    try:
        send_mail(
            subject=_("تفعيل حسابك — نظام التدقيق الموحّد"),
            message=_(
                "أُنشئ لك حساب في نظام التدقيق الموحّد. لتعيين كلمة المرور استخدم الرابط التالي مرة واحدة خلال %(minutes)s دقيقة:\n%(link)s\n"
                "يصلك اسم المستخدم بقناة منفصلة. إن انتهت صلاحية الرابط فاطلب رابطاً جديداً من «نسيت كلمة المرور»."
            )
            % {"minutes": settings.PASSWORD_RESET_TOKEN_MINUTES, "link": link},
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
            fail_silently=False,
        )
    except Exception as exc:
        with transaction.atomic():
            record(
                "email_send_failed",
                actor=None,
                ip=ip,
                object_type="User",
                object_id=user_id,
                result=AuditEvent.RESULT_FAILED,
                error=exc.__class__.__name__,
            )


def _create_account_from_request(request, request_row, full_name):
    """ينشئ الحساب بمواصفات الطلب المعتمد حرفياً، بلا كلمة مرور معروفة لأحد، مع حدث التدقيق في المعاملة نفسها.

    يُعيد المستخدم الجديد، أو يرمي ValidationError إن خالفت المواصفات قواعد النموذج.
    """

    with transaction.atomic():
        user = User(
            username=request_row.target_username,
            email=request_row.target_email,
            full_name=full_name,
            role=request_row.target_role,
            division=request_row.target_division or "",
            entity=request_row.target_entity,
            must_change_password=True,
            classification="secret",
            circulation_scope="limited_distribution",
        )
        user.set_unusable_password()
        user.full_clean()
        user.save()
        raw_token = secrets.token_urlsafe(32)
        PasswordResetToken.objects.create(
            user=user,
            token_hash=hash_reset_token(raw_token),
            requested_ip=None,
            expires_at=timezone.now() + timedelta(minutes=settings.PASSWORD_RESET_TOKEN_MINUTES),
        )
        ip = client_ip(request)
        record(
            "user_created",
            actor=request_row.executed_by,
            ip=ip,
            object_type="User",
            object_id=user.id,
            target=user.username,
            role=request_row.target_role.code,
            access_request=str(request_row.id),
            credential_delivery="activation_link",
        )
        _notify_account_security(user, detail="user_created")
        link = _system_link(request, reverse("accounts:password_reset", args=[raw_token]))
        user_id, email = user.id, user.email
        transaction.on_commit(lambda: _send_account_activation_email(user_id, email, link, ip))
    return user


@require_permission("users.manage")
def admin_user_create(request):
    executed = (
        AccessRequest.objects.filter(
            status=AccessRequest.STATUS_EXECUTED,
            request_type=AccessRequest.TYPE_CREATE_ACCOUNT,
            executed_by=request.user,
        )
        .values_list("target_username", flat=True)
    )
    used = set(User.objects.values_list("username", flat=True))
    available = [u for u in executed if u not in used]
    form = UserCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        target = data["username"].strip()
        if User.objects.filter(username=target).exists():
            form.add_error(None, _(NO_APPROVED_REQUEST_MSG))
        else:
            with transaction.atomic():
                # يُقرأ الطلب مقفلاً ويُعاد فحص فصل المهام ومواصفاته تحت القفل؛ لا يُؤخذ من النموذج إلا الاسم الكامل.
                request_row = (
                    AccessRequest.objects.select_for_update()
                    .filter(
                        target_username=target,
                        request_type=AccessRequest.TYPE_CREATE_ACCOUNT,
                        status=AccessRequest.STATUS_EXECUTED,
                        executed_by=request.user,
                    )
                    .order_by("-executed_at", "-created_at")
                    .first()
                )
                if (
                    request_row is None
                    or not request_row.approved_by_id
                    or not request_row.requested_by_id
                    or request_row.executed_by_id != request.user.id
                    or request_row.approved_by_id == request_row.requested_by_id
                    or request_row.approved_by_id == request_row.executed_by_id
                    or request_row.requested_by_id == request_row.executed_by_id
                    or User.objects.filter(username=target).exists()
                ):
                    transaction.set_rollback(True)
                    form.add_error(None, _(NO_APPROVED_REQUEST_MSG))
                elif request_row.target_role_id is None or not request_row.target_email:
                    transaction.set_rollback(True)
                    form.add_error(None, _(INCOMPLETE_CREATE_REQUEST_MSG))
                else:
                    try:
                        _create_account_from_request(request, request_row, data["full_name"])
                    except ValidationError as exc:
                        transaction.set_rollback(True)
                        for message in exc.messages:
                            form.add_error(None, message)
                    else:
                        messages.success(
                            request,
                            _("أُنشئ الحساب بمواصفات الطلب المعتمد، وأُرسل رابط تعيين كلمة المرور لمرة واحدة إلى البريد المسجل. سلّم اسم المستخدم لصاحبه بقناة أخرى."),
                        )
                        return saved(request, redirect("accounts:admin_users"))

    return render_editor(request, "accounts/admin_user_create.html", {"form": form, "available_requests": available})


@require_POST
@require_permission("users.manage")
def admin_user_unlock(request, user_id):
    target = get_object_or_404(User, id=user_id, is_deleted=False)
    with transaction.atomic():
        target.locked_until = None
        target.failed_login_count = 0
        target.save(update_fields=["locked_until", "failed_login_count"])
        event = record("account_unlocked", actor=request.user, ip=client_ip(request), object_type="User", object_id=target.id, target=target.username)
        notification_service.notify_account_unlocked(target, actor=request.user, audit_event=event)
    _notify_account_security(target, detail="account_unlocked")
    messages.success(request, _("فُتح قفل الحساب."))
    return redirect("accounts:admin_users")


@require_POST
@require_permission("mfa.reset")
def admin_user_mfa_reset(request, user_id):
    target = get_object_or_404(User, id=user_id, is_deleted=False)
    if target.id == request.user.id:
        # فصل المهام (ن-02، PRD A5): إعادة ضبط المصادقة الثنائية تتم لمستخدم آخر بيد مدير آخر، لا لنفسه
        messages.error(request, _("لا يجوز إعادة ضبط المصادقة الثنائية لحسابك بنفسك؛ يتولاها مدير آخر."))
        return redirect("accounts:admin_users")
    reason = (request.POST.get("reason") or "").strip()
    if not reason:
        messages.error(request, _(MISSING_RESET_REASON_MSG))
        return redirect("accounts:admin_users")
    if len(reason) > 500:
        messages.error(request, _("سبب إعادة الضبط يتجاوز الحد الأقصى (500 حرف)."))
        return redirect("accounts:admin_users")
    with transaction.atomic():
        target.mfa_secret_encrypted = None
        target.mfa_enabled_at = None
        target.totp_failed_count = 0
        target.totp_blocked_until = None
        target.save(update_fields=["mfa_secret_encrypted", "mfa_enabled_at", "totp_failed_count", "totp_blocked_until"])
        target.recovery_codes.all().delete()
        UserSession.invalidate_user_sessions(target, UserSession.REASON_ADMIN)
        event = record("mfa_reset", actor=request.user, ip=client_ip(request), object_type="User", object_id=target.id, target=target.username, reason=reason)
        notification_service.notify_mfa_reset(target, actor=request.user, audit_event=event)
    _notify_account_security(target, detail="mfa_reset")
    messages.success(request, _("أُعيد ضبط المصادقة الثنائية وسيُلزم المستخدم بتفعيلك جديدة عند دخوله."))
    return redirect("accounts:admin_users")


@require_POST
@require_permission("users.manage")
def admin_user_force_password_change(request, user_id):
    """PRD A14 (م-10): عند الاشتباه باختراق كلمة المرور يُلزم مدير التطبيق صاحبها بتغييرها وتُبطل جلساته، بسبب موثّق."""
    target = get_object_or_404(User, id=user_id, is_deleted=False)
    reason = (request.POST.get("reason") or "").strip()
    if not reason or len(reason) > 500:
        messages.error(request, _("يجب ذكر سبب الإلزام بتغيير كلمة المرور (500 حرف كحد أقصى)."))
        return redirect("accounts:admin_users")
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=target.pk)
        locked.must_change_password = True
        locked.save(update_fields=["must_change_password"])
        UserSession.invalidate_user_sessions(locked, UserSession.REASON_ADMIN)
        record(
            "password_change_enforced",
            actor=request.user,
            ip=client_ip(request),
            object_type="User",
            object_id=locked.id,
            target=locked.username,
            reason=reason,
        )
    _notify_account_security(target, detail="password_change_enforced")
    messages.success(request, _("أُلزم المستخدم بتغيير كلمة المرور عند دخوله التالي وأُبطلت جلساته."))
    return redirect("accounts:admin_users")


@require_POST
@require_permission("users.manage")
def admin_user_head_title(request, user_id):
    """يضبط صفة صاحب دور head: مدير القسم أو معاونه (docs/specs/correspondence.md §5.2)."""
    target = get_object_or_404(User, id=user_id, is_deleted=False)
    form = HeadTitleForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("اختر الصفة من القائمة."))
        return redirect("accounts:admin_users")
    new_title = form.cleaned_data["head_title"]
    with transaction.atomic():
        # الدور يُقرأ تحت القفل: تغييره المتزامن يُسقط الصفة فلا تُكتب بعده لدور آخر.
        # `no_key`: لا يمنع فحص المفتاح الأجنبي، وإلا تجمّد مع من سجّل حدثاً باسم هذا الحساب ولم تُثبَّت معاملته
        locked = User.objects.select_for_update(no_key=True).get(pk=target.pk)
        if not locked.may_hold_head_title:
            messages.error(request, _("لا تُضبط الصفة إلا لحساب بدور مدير القسم ومعاونه."))
            return redirect("accounts:admin_users")
        old_title = locked.head_title
        if new_title == old_title:
            messages.info(request, _("الصفة المختارة هي الصفة الحالية؛ لم يتغير شيء."))
            return redirect("accounts:admin_users")
        locked.head_title = new_title
        locked.save(update_fields=["head_title", "updated_at"])
        record(
            "user_head_title_changed",
            actor=request.user,
            ip=client_ip(request),
            object_type="User",
            object_id=locked.id,
            target=locked.username,
            old_title=old_title,
            new_title=new_title,
        )
    _notify_account_security(locked, detail="user_head_title_changed")
    messages.success(request, _("ضُبطت صفة المستخدم."))
    return redirect("accounts:admin_users")


@require_POST
@require_permission("users.manage")
def admin_user_deactivate(request, user_id):
    target = get_object_or_404(User, id=user_id, is_deleted=False)
    if target.id == request.user.id:
        messages.error(request, _("لا يمكن تعطيل حسابك الخاص."))
        return redirect("accounts:admin_users")
    with transaction.atomic():
        target.is_active = False
        target.save(update_fields=["is_active"])
        UserSession.invalidate_user_sessions(target, UserSession.REASON_ADMIN)
        record("user_deactivated", actor=request.user, ip=client_ip(request), object_type="User", object_id=target.id, target=target.username)
    _notify_account_security(target, detail="user_deactivated")
    messages.success(request, _("عُطِّل الحساب وأُبطلت جلساته."))
    return redirect("accounts:admin_users")


@require_POST
@require_permission("users.manage")
def admin_user_activate(request, user_id):
    """إعادة التفعيل منحٌ للوصول فتمر بطلب reactivate_account معتمد من جهة أخرى وينفّذه طرف ثالث (ن-02، PRD A15)."""
    target = get_object_or_404(User, id=user_id, is_deleted=False)
    with transaction.atomic():
        row = (
            AccessRequest.objects.select_for_update()
            .filter(
                request_type=AccessRequest.TYPE_REACTIVATE_ACCOUNT,
                target_username=target.username,
                status=AccessRequest.STATUS_APPROVED,
            )
            .order_by("-approved_at")
            .first()
        )
        if row is None:
            messages.error(request, _("لا يوجد طلب إعادة تفعيل معتمد من جهة أخرى لهذا المستخدم؛ سجّل طلب وصول أولاً."))
            return redirect("accounts:admin_users")
        error = _run_approved_request(request, row)
        if error:
            transaction.set_rollback(True)
            messages.error(request, error)
            return redirect("accounts:admin_users")
    _notify_account_security(target, detail="user_activated")
    messages.success(request, _("فُعِّل الحساب من جديد."))
    return redirect("accounts:admin_users")


ROLE_DISPLAY_ORDER = {"head": 0, "supervisor": 1, "auditor": 2, "viewer": 3, "sysadmin": 4, "auditee": 5}


@require_permission("users.manage")
def admin_roles(request):
    roles = sorted(Role.objects.all(), key=lambda role: (ROLE_DISPLAY_ORDER.get(role.code, 99), role.code))
    permissions = list(Permission.objects.all().order_by("code"))
    granted = set(RolePermission.objects.values_list("role__code", "permission__code"))
    rows = [
        {
            "permission": permission,
            "cells": [
                {
                    "role": role,
                    "granted": (is_granted := (role.code, permission.code) in granted),
                    "inert": inert_reason(role.code, permission.code) if is_granted else None,
                }
                for role in roles
            ],
        }
        for permission in permissions
    ]
    direct_grants = UserPermission.objects.select_related(
        "user", "user__role", "permission", "granted_by", "access_request"
    ).order_by("user__username", "permission__code")
    for grant in direct_grants:
        grant.inert = inert_reason(grant.user.role.code if grant.user.role_id else None, grant.permission.code)
    return render(request, "accounts/admin_roles.html", {"roles": roles, "rows": rows, "direct_grants": direct_grants})


@require_permission("users.manage")
def admin_access_requests(request):
    form = AccessRequestForm()
    if request.method == "POST":
        form = AccessRequestForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                row = form.save(commit=False)
                row.requested_by = request.user
                row.save()
                event = record(
                    "access_request_created",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="AccessRequest",
                    object_id=row.id,
                    target=row.target_username,
                    request_type=row.request_type,
                    **({"reason": row.reason} if row.reason else {}),
                )
                notification_service.notify_access_request(row, actor=request.user, audit_event=event, created=True)
            messages.success(request, _("سُجِّل الطلب وينتظر اعتماد جهة أخرى."))
            return saved(request, redirect("accounts:admin_access_requests"))
    if is_editor(request):
        return render_editor(request, "accounts/_access_editor.html", {"form": form})
    requests_list = AccessRequest.objects.select_related("requested_by", "approved_by", "rejected_by", "executed_by").order_by("-created_at")[:100]
    return render(request, "accounts/admin_access_requests.html", {"form": form, "requests_list": requests_list})


@require_POST
@require_permission("users.manage")
def admin_access_request_decide(request, request_id):
    decision = request.POST.get("decision")
    with transaction.atomic():
        row = AccessRequest.objects.select_for_update().filter(id=request_id).first()
        if row is None:
            raise Http404
        if row.requested_by and row.requested_by.id == request.user.id:
            messages.error(request, _("لا يجوز اعتماد طلب أنشأته بنفسك (فصل المهام)."))
            return redirect("accounts:admin_access_requests")
        if row.target_username == request.user.username:
            messages.error(request, _("لا يجوز لصاحب الحساب المستهدف أن يعتمد الطلب أو ينفّذه (فصل المهام)."))
            return redirect("accounts:admin_access_requests")
        if row.status != AccessRequest.STATUS_PENDING:
            messages.error(request, _("الحالة الحالية للطلب لا تسمح بالاعتماد."))
            return redirect("accounts:admin_access_requests")
        if decision == "approve":
            row.status = AccessRequest.STATUS_APPROVED
            row.approved_by = request.user
            row.approved_at = timezone.now()
            row.save()
            event = record("access_request_approved", actor=request.user, ip=client_ip(request), object_type="AccessRequest", object_id=row.id, target=row.target_username)
            notification_service.notify_access_request(row, actor=request.user, audit_event=event)
            messages.success(request, _("اعتُمد الطلب؛ نفّذ الإجراء المرتبط به لإتمامه."))
        else:
            row.status = AccessRequest.STATUS_REJECTED
            row.rejected_by = request.user
            row.rejected_at = timezone.now()
            row.save()
            event = record("access_request_rejected", actor=request.user, ip=client_ip(request), object_type="AccessRequest", object_id=row.id, target=row.target_username)
            notification_service.notify_access_request(row, actor=request.user, audit_event=event)
            messages.info(request, _("رُفض الطلب."))
    return redirect("accounts:admin_access_requests")


def _breaks_admin_content_separation(role_code: str, permission_code: str) -> bool:
    """PRD 9.2 و9.5: مدير التطبيق يدير الحسابات والإعدادات بلا اطلاع على محتوى التدقيق، وأدوار التدقيق لا تدير النظام (م-54).

    فلا يُمنح دور sysadmin غير صلاحياته المعتمدة، ولا تُمنح صلاحيات الإدارة لغيره.
    """
    from apps.accounts.management.commands.seed_roles import ADMIN_PERMISSIONS, MATRIX

    if role_code == "sysadmin":
        return permission_code not in MATRIX["sysadmin"]
    return permission_code in ADMIN_PERMISSIONS


def _execute_access_request(row, executor):
    """ينفّذ التغيير الفعلي المرتبط بالطلب داخل معاملة قائمة؛ يرمي ValueError عند الاستحالة."""
    if row.request_type == AccessRequest.TYPE_CREATE_ACCOUNT:
        return None
    if row.request_type == AccessRequest.TYPE_REACTIVATE_ACCOUNT:
        target = User.objects.select_for_update().filter(username=row.target_username, is_deleted=False).first()
        if target is None or target.is_active:
            raise ValueError(_("لا يوجد حساب معطَّل بهذا الاسم."))
        target.is_active = True
        target.save(update_fields=["is_active", "updated_at"])
        return {"reactivated_user_id": str(target.id)}
    if row.request_type == AccessRequest.TYPE_REVOKE_PERMISSION:
        # السحب يُنفَّذ ولو كان الحساب معطَّلاً، فلا تبقى صلاحية شخصية معلّقة تعود بإعادة التفعيل
        target = User.objects.select_for_update().filter(username=row.target_username, is_deleted=False).first()
        grant = (
            # القفل على صف المنح وحده: PostgreSQL لا تقبل FOR UPDATE على الطرف الاختياري من الربط الخارجي
            UserPermission.objects.select_for_update(of=("self",))
            .select_related("permission", "granted_by", "access_request")
            .filter(user=target, permission_id=row.target_permission_id)
            .first()
            if target is not None
            else None
        )
        if grant is None:
            raise ValueError(_("لا توجد صلاحية شخصية بهذا الاسم لهذا المستخدم."))
        change = {
            "role": target.role.code if target.role_id else "",
            "permission": grant.permission.code,
            "scope": "user",
            "target_user_id": str(target.id),
            "reason": row.reason,
            "granted_at": grant.granted_at.isoformat(),
            "granted_by": grant.granted_by.username if grant.granted_by_id else "",
            "granted_via_request": str(grant.access_request_id) if grant.access_request_id else "",
        }
        grant.delete()
        return change
    target = (
        User.objects.select_for_update()
        .filter(username=row.target_username, is_active=True, is_deleted=False)
        .first()
    )
    if target is None:
        raise ValueError(_("المستخدم المستهدف غير موجود أو غير مفعّل."))
    if row.request_type == AccessRequest.TYPE_CHANGE_ROLE:
        if row.target_role_id is None:
            raise ValueError(_("الطلب لا يحدد الدور المطلوب."))
        if row.target_role.code == "auditee" and target.entity_id is None:
            raise ValueError(_("لا يمكن إسناد دور عميل التدقيق لحساب غير مرتبط بكيان."))
        old_role = target.role
        old_head_title = target.head_title
        target.role = row.target_role
        if not target.may_hold_head_title:
            target.head_title = HeadTitle.UNSET
        # تطبيع الحقول التابعة للدور ثم تحقق النموذج كاملاً (ن-05): لا شعبة لعميل التدقيق ولا كيان لغيره
        if row.target_role.code == "auditee":
            target.division = ""
        else:
            target.entity = None
        try:
            target.full_clean()
        except ValidationError as exc:
            raise ValueError(" ".join(exc.messages)) from exc
        target.save(update_fields=["role", "head_title", "division", "entity", "updated_at"])
        # المنح المباشر قُدِّر للدور السابق؛ يسقط عند تغيير الدور ويُطلب من جديد إن لزم (أقل الصلاحيات)
        direct = UserPermission.objects.filter(user=target)
        revoked = sorted(direct.values_list("permission__code", flat=True))
        direct.delete()
        UserSession.invalidate_user_sessions(target, UserSession.REASON_ADMIN)
        change = {
            "old_role": old_role.code if old_role else "",
            "new_role": row.target_role.code,
        }
        if revoked:
            change["revoked_direct_permissions"] = revoked
        if old_head_title != target.head_title:
            change["cleared_head_title"] = old_head_title
            change["target_user_id"] = str(target.id)
        return change
    if row.request_type == AccessRequest.TYPE_GRANT_PERMISSION:
        if row.target_permission_id is None:
            raise ValueError(_("الطلب لا يحدد الصلاحية المطلوبة."))
        if target.role_id is None:
            raise ValueError(_("المستخدم المستهدف بلا دور؛ لا يمكن منح صلاحية مباشرة."))
        if _breaks_admin_content_separation(target.role.code, row.target_permission.code):
            raise ValueError(_("هذه الصلاحية تخالف فصل إدارة النظام عن محتوى التدقيق؛ لا تُمنح لهذا الدور."))
        if not target.is_eligible_for(row.target_permission.code):
            raise ValueError(INELIGIBLE_ROLE_MSG)
        if target.has_permission(row.target_permission.code):
            raise ValueError(_("الصلاحية متاحة أصلاً للمستخدم المستهدف."))
        # المنح للمستخدم المستهدف وحده لا لدوره كله، فلا يكتسبها بقية أعضاء الدور (قرار المالك، مبدأ أقل الصلاحيات)
        UserPermission.objects.create(
            user=target,
            permission=row.target_permission,
            access_request=row,
            granted_by=executor,
        )
        return {
            "role": target.role.code,
            "permission": row.target_permission.code,
            "scope": "user",
            "target_user_id": str(target.id),
        }
    raise ValueError(_("نوع طلب غير معروف."))


def _run_approved_request(request, row):
    """يفحص فصل المهام وينفّذ طلباً معتمداً مقفلاً ويسجّله داخل المعاملة القائمة؛ يعيد رسالة خطأ أو None."""
    if row.status != AccessRequest.STATUS_APPROVED:
        return _("لا يُنفَّذ الطلب إلا بعد اعتماده.")
    if row.approved_by_id == request.user.id:
        return _("لا يجوز لمن اعتمد الطلب أن ينفّذه (فصل المهام).")
    if row.requested_by_id == request.user.id:
        return _("لا يجوز لصاحب الطلب أن ينفّذه (فصل المهام).")
    if row.target_username == request.user.username:
        # المستهدف لا يمنح نفسه الوصول ولو كان طرفاً ثالثاً في السلسلة (م-54)
        return _("لا يجوز لصاحب الحساب المستهدف أن يعتمد الطلب أو ينفّذه (فصل المهام).")
    try:
        change = _execute_access_request(row, request.user)
    except ValueError as exc:
        return str(exc)
    row.status = AccessRequest.STATUS_EXECUTED
    row.executed_by = request.user
    row.executed_at = timezone.now()
    row.save(update_fields=["status", "executed_by", "executed_at"])
    event = record(
        "access_request_executed",
        actor=request.user,
        ip=client_ip(request),
        object_type="AccessRequest",
        object_id=row.id,
        target=row.target_username,
        request_type=row.request_type,
        **(change or {}),
    )
    notification_service.notify_access_request(row, actor=request.user, audit_event=event)
    if row.request_type == AccessRequest.TYPE_REACTIVATE_ACCOUNT:
        record(
            "user_activated",
            actor=request.user,
            ip=client_ip(request),
            object_type="User",
            object_id=change["reactivated_user_id"],
            target=row.target_username,
            access_request=str(row.id),
        )
    if change and "cleared_head_title" in change:
        record(
            "user_head_title_changed",
            actor=request.user,
            ip=client_ip(request),
            object_type="User",
            object_id=change["target_user_id"],
            target=row.target_username,
            old_title=change["cleared_head_title"],
            new_title="",
            access_request=str(row.id),
        )
    return None


@require_POST
@require_permission("users.manage")
def admin_access_request_execute(request, request_id):
    with transaction.atomic():
        row = AccessRequest.objects.select_for_update().filter(id=request_id).first()
        if row is None:
            raise Http404
        error = _run_approved_request(request, row)
        if error:
            transaction.set_rollback(True)
            messages.error(request, error)
            return redirect("accounts:admin_access_requests")
    _notify_account_security(User.objects.filter(username=row.target_username).first() or request.user, detail="access_request_executed")
    if row.request_type == AccessRequest.TYPE_CREATE_ACCOUNT:
        messages.success(request, _("عُلِّم الطلب كمنفَّذ؛ أكمل إنشاء الحساب من صفحة إنشاء مستخدم."))
    else:
        messages.success(request, _("نُفِّذ الطلب وسُجِّل التغيير الفعلي في سجل التدقيق."))
    return redirect("accounts:admin_access_requests")
