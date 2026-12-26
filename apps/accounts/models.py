import hashlib
import re
import uuid

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.eligibility import eligible_roles, role_is_eligible
from apps.accounts.managers import UserManager


class Division(models.TextChoices):
    FINANCIAL_AUDIT = "financial_audit", _("شعبة التدقيق المالي")
    CONTROL = "control", _("شعبة الرقابة")
    SETTLEMENTS_RECONCILIATION = "settlements_reconciliation", _("شعبة تدقيق ومطابقة التسويات والمصارف")
    IT_PAYMENT_SYSTEMS = "it_payment_systems", _("شعبة تدقيق تقنية المعلومات وأنظمة الدفع الإلكتروني")


class HeadTitle(models.TextChoices):
    """صفة صاحب دور head: يميّز بها النظام المدير من معاونه (docs/specs/correspondence.md §5.2)."""

    UNSET = "", _("غير محدد")
    DIRECTOR = "director", _("مدير القسم")
    DEPUTY = "deputy", _("معاون المدير")


EMAIL_DOMAIN = "alsaqi.iq"
email_domain_validator = RegexValidator(
    rf"^[^@]+@{re.escape(EMAIL_DOMAIN)}$",
    message=_("يجب أن يكون البريد الإلكتروني على نطاق @%(domain)s.") % {"domain": EMAIL_DOMAIN},
    code="email_domain",
)


class Role(models.Model):
    code = models.CharField(max_length=32, unique=True)
    name_ar = models.CharField(max_length=120)
    name_en = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return self.name_ar


class Permission(models.Model):
    code = models.CharField(max_length=64, unique=True)
    name_ar = models.CharField(max_length=200)
    name_en = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return self.code


class RolePermission(models.Model):
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="role_permissions")
    permission = models.ForeignKey(Permission, on_delete=models.CASCADE, related_name="+")
    granted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["role", "permission"], name="uniq_role_permission"),
        ]


class User(AbstractBaseUser, PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = models.CharField(max_length=150, unique=True)
    email = models.EmailField(
        unique=True,
        validators=[email_domain_validator],
        error_messages={"unique": _("هذا البريد مستخدم مسبقاً.")},
    )
    full_name = models.CharField(max_length=200)
    role = models.ForeignKey(Role, null=True, blank=True, on_delete=models.PROTECT, related_name="users")
    head_title = models.CharField(max_length=16, choices=HeadTitle.choices, blank=True, default=HeadTitle.UNSET)
    division = models.CharField(max_length=32, choices=Division.choices, blank=True)
    entity = models.ForeignKey(
        "universe.AuditableEntity",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="auditee_users",
    )
    mfa_secret_encrypted = models.BinaryField(null=True, blank=True, editable=False)
    mfa_enabled_at = models.DateTimeField(null=True, blank=True, editable=False)
    totp_failed_count = models.PositiveSmallIntegerField(default=0, editable=False)
    totp_blocked_until = models.DateTimeField(null=True, blank=True, editable=False)
    totp_last_timestep = models.BigIntegerField(null=True, blank=True, editable=False)
    recovery_failed_count = models.PositiveSmallIntegerField(default=0, editable=False)
    recovery_blocked_until = models.DateTimeField(null=True, blank=True, editable=False)
    failed_login_count = models.PositiveSmallIntegerField(default=0, editable=False)
    locked_until = models.DateTimeField(null=True, blank=True, editable=False)
    must_change_password = models.BooleanField(default=False, editable=False)
    password_changed_at = models.DateTimeField(null=True, blank=True, editable=False)
    policy_notice_version = models.CharField(max_length=16, blank=True, editable=False)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    is_deleted = models.BooleanField(default=False)
    classification = models.CharField(max_length=32, default="secret", blank=False)
    circulation_scope = models.CharField(max_length=32, default="limited_distribution", blank=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["email", "full_name"]

    class Meta:
        pass

    def __str__(self):
        return f"{self.full_name} ({self.username})"

    @property
    def mfa_enabled(self) -> bool:
        return self.mfa_enabled_at is not None

    @property
    def mfa_secret_plaintext(self) -> str:
        from apps.accounts.crypto import decrypt_secret, mfa_context

        if not self.mfa_secret_encrypted:
            return ""
        # مربوط بالمستخدم ولا تُقبل الصيغة القديمة غير المربوطة (ن-06): ترحيل 0009 أعاد تغليف الأسرار القائمة
        return decrypt_secret(bytes(self.mfa_secret_encrypted), mfa_context(self.pk), allow_legacy=False)

    def set_mfa_secret(self, plaintext: str) -> None:
        from apps.accounts.crypto import encrypt_secret, mfa_context

        self.mfa_secret_encrypted = encrypt_secret(plaintext, mfa_context(self.pk))

    def is_locked(self) -> bool:
        return self.locked_until is not None and self.locked_until > timezone.now()

    def is_totp_blocked(self) -> bool:
        return self.totp_blocked_until is not None and self.totp_blocked_until > timezone.now()

    def password_expired(self) -> bool:
        if not self.password_changed_at:
            return True
        return (timezone.now() - self.password_changed_at).days >= settings.PASSWORD_EXPIRY_DAYS

    @property
    def may_hold_head_title(self) -> bool:
        return self.role_id is not None and self.role.code == "head"

    def is_eligible_for(self, code: str) -> bool:
        # الدور لا يُقرأ من القاعدة لصلاحية بلا قيد أهلية
        return eligible_roles(code) is None or role_is_eligible(self.role.code if self.role_id else None, code)

    def has_permission(self, code: str) -> bool:
        if not self.is_eligible_for(code):
            return False
        if self.is_superuser:
            return True
        if self.role_id is None:
            return False
        return code in self._permission_codes()

    def _permission_codes(self) -> frozenset:
        """صلاحيات الدور تُقرأ مرة واحدة لكل نسخة (أي لكل طلب) بدل استعلام لكل فحص (ن-47).

        المفتاح معرّف الدور، فتغيير الدور على النسخة نفسها يعيد القراءة.
        """
        cached = getattr(self, "_permission_cache", None)
        if cached is None or cached[0] != self.role_id:
            # الصلاحيات الممنوحة للمستخدم بعينه عبر طلب وصول منفَّذ تُضاف إلى صلاحيات دوره ولا تمس غيره؛
            # استعلام واحد بشرطين فرعيين حتى يبقى الفحص المتكرر استعلاماً واحداً لكل طلب (ن-47)
            # رمز الدور في الاستعلام نفسه، فتُسقَط صلاحية غير المؤهل بلا استعلام ثانٍ
            rows = (
                Permission.objects.filter(
                    models.Q(id__in=RolePermission.objects.filter(role_id=self.role_id).values("permission_id"))
                    | models.Q(id__in=UserPermission.objects.filter(user_id=self.pk).values("permission_id"))
                )
                .annotate(role_code=models.Subquery(Role.objects.filter(pk=self.role_id).values("code")))
                .values_list("code", "role_code")
            )
            cached = (self.role_id, frozenset(code for code, role_code in rows if role_is_eligible(role_code, code)))
            self._permission_cache = cached
        return cached[1]

    def set_password(self, raw_password):
        super().set_password(raw_password)
        self.password_changed_at = timezone.now()

    def clean(self):
        super().clean()
        if self.role and self.role.code == "auditee" and self.division:
            raise ValidationError({"division": _("لا تُحدَّد الشعبة لعميل التدقيق.")})
        if self.head_title and not self.may_hold_head_title:
            raise ValidationError({"head_title": _("لا تُضبط الصفة إلا لحساب بدور مدير القسم ومعاونه.")})
        if self.entity_id and (not self.role or self.role.code != "auditee"):
            raise ValidationError({"entity": _("لا يُربط الكيان إلا بحساب عميل التدقيق.")})
        if self.role and self.role.code == "auditee" and not self.entity_id:
            # عميل التدقيق يرى بيانات كيانه فقط؛ بلا كيان لا نطاق له (ن-05)
            raise ValidationError({"entity": _("يجب ربط حساب عميل التدقيق بكيان.")})


class PasswordHistory(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="password_history")
    password_hash = models.CharField(max_length=256)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class RecoveryCode(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="recovery_codes")
    code_hash = models.CharField(max_length=256)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    @classmethod
    def rotate_for(cls, user, codes: list[str]) -> None:
        user.recovery_codes.all().delete()
        for code in codes:
            cls.objects.create(user=user, code_hash=make_password(code))

    def check_and_consume(self, raw_code: str) -> bool:
        if not check_password(raw_code.strip().upper(), self.code_hash):
            return False
        updated = type(self).objects.filter(pk=self.pk, used_at__isnull=True).update(used_at=timezone.now())
        return updated == 1


def hash_reset_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class PasswordResetToken(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="password_reset_tokens")
    token_hash = models.CharField(max_length=256, unique=True)
    requested_ip = models.GenericIPAddressField(null=True, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    def is_valid(self) -> bool:
        return self.used_at is None and self.expires_at > timezone.now()

    def consume(self) -> bool:
        updated = type(self).objects.filter(pk=self.pk, used_at__isnull=True).update(used_at=timezone.now())
        if updated:
            self.used_at = timezone.now()
        return bool(updated)


class UserSession(models.Model):
    REASON_LOGOUT = "logout"
    REASON_NEW_LOGIN = "new_login"
    REASON_ADMIN = "admin"
    REASON_PASSWORD_CHANGE = "password_change"
    REASON_IDLE_TIMEOUT = "idle_timeout"
    REASON_MAX_AGE = "max_age"
    REASON_CHOICES = [
        (REASON_LOGOUT, _("خروج")),
        (REASON_NEW_LOGIN, _("دخول جديد")),
        (REASON_ADMIN, _("إداري")),
        (REASON_PASSWORD_CHANGE, _("تغيير كلمة المرور")),
        (REASON_IDLE_TIMEOUT, _("خمول")),
        (REASON_MAX_AGE, _("انتهاء المدة القصوى للجلسة")),
    ]

    session_key = models.CharField(max_length=64, unique=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="user_sessions")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(default=timezone.now)
    invalidated_reason = models.CharField(max_length=32, choices=REASON_CHOICES, blank=True)

    @classmethod
    def invalidate_user_sessions(cls, user, reason: str, exclude_key: str = "") -> int:
        active = cls.objects.filter(user=user, invalidated_reason="")
        if exclude_key:
            active = active.exclude(session_key=exclude_key)
        return active.update(invalidated_reason=reason)


class AccessRequest(models.Model):
    TYPE_CREATE_ACCOUNT = "create_account"
    TYPE_CHANGE_ROLE = "change_role"
    TYPE_GRANT_PERMISSION = "grant_permission"
    TYPE_REVOKE_PERMISSION = "revoke_permission"
    TYPE_REACTIVATE_ACCOUNT = "reactivate_account"
    TYPE_CHOICES = [
        (TYPE_CREATE_ACCOUNT, _("إنشاء حساب")),
        (TYPE_CHANGE_ROLE, _("تغيير دور")),
        (TYPE_GRANT_PERMISSION, _("منح صلاحية")),
        (TYPE_REVOKE_PERMISSION, _("سحب صلاحية شخصية")),
        (TYPE_REACTIVATE_ACCOUNT, _("إعادة تفعيل حساب")),
    ]
    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_EXECUTED = "executed"
    STATUS_CHOICES = [
        (STATUS_PENDING, _("بانتظار الموافقة")),
        (STATUS_APPROVED, _("معتمد")),
        (STATUS_REJECTED, _("مرفوض")),
        (STATUS_EXECUTED, _("منفَّذ")),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request_type = models.CharField(max_length=32, choices=TYPE_CHOICES)
    target_username = models.CharField(max_length=150)
    requested_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="access_requests_requested")
    approved_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="access_requests_approved")
    approved_at = models.DateTimeField(null=True, blank=True)
    rejected_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="access_requests_rejected")
    rejected_at = models.DateTimeField(null=True, blank=True)
    executed_at = models.DateTimeField(null=True, blank=True)
    executed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="access_requests_executed")
    target_role = models.ForeignKey(
        Role,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="access_requests_target_role",
    )
    target_permission = models.ForeignKey(
        Permission,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="access_requests_target_permission",
    )
    # مواصفات الحساب الجديد في طلب create_account: يعتمدها المعتمِد وتُفرض حرفياً عند الإنشاء
    # فلا يختار المنفّذ الدور أو البريد أو الشعبة أو الكيان (PRD A15، CBI 8.1.4).
    target_email = models.EmailField(blank=True, validators=[email_domain_validator])
    target_division = models.CharField(max_length=32, choices=Division.choices, blank=True)
    target_entity = models.ForeignKey(
        "universe.AuditableEntity",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="access_requests_target_entity",
    )
    reference = models.CharField(max_length=200, blank=True)
    # سبب الطلب: إلزامي لسحب الصلاحية الشخصية ويُسجَّل مع التنفيذ في سجل التدقيق
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]


class UserPermission(models.Model):
    """صلاحية ممنوحة لمستخدم بعينه عبر طلب وصول معتمد ومنفَّذ، لا لدوره كله (مبدأ أقل الصلاحيات، PRD A15)."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="direct_permissions")
    permission = models.ForeignKey(Permission, on_delete=models.PROTECT, related_name="+")
    access_request = models.ForeignKey(
        AccessRequest, null=True, blank=True, on_delete=models.PROTECT, related_name="direct_permission_grants"
    )
    granted_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    granted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "permission"], name="uniq_user_permission"),
        ]

    def __str__(self):
        return f"{self.user_id}:{self.permission_id}"


def users_with_permission_q(code):
    """شرط المستخدمين الذين يملكون صلاحية عبر دورهم أو بمنح مباشر لهم، ودورهم مؤهل لها."""
    granted = models.Q(role__role_permissions__permission__code=code) | models.Q(direct_permissions__permission__code=code)
    roles = eligible_roles(code)
    return granted if roles is None else granted & models.Q(role__code__in=roles)
