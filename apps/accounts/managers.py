from django.contrib.auth.base_user import BaseUserManager


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create(self, username, email, full_name, password, **extra):
        if not email:
            raise ValueError("البريد الإلكتروني إلزامي")
        user = self.model(
            username=username,
            email=self.normalize_email(email),
            full_name=full_name,
            **extra,
        )
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, username, email=None, full_name="", password=None, **extra):
        extra.setdefault("is_superuser", False)
        return self._create(username, email, full_name, password, **extra)

    def create_superuser(self, username, email=None, full_name="", password=None, **extra):
        from django.conf import settings

        if not settings.DEBUG:
            # المستخدم المميز يتخطى مصفوفة الصلاحيات ومسار طلب الوصول (PRD A15)؛ يُسمح به في التطوير فقط (م-54)
            raise ValueError("لا يُنشأ مستخدم مميز (superuser) خارج وضع التطوير؛ استخدم seed_first_admin ومسار طلب الوصول.")
        extra.setdefault("is_superuser", True)
        extra.setdefault("is_staff", True)
        if extra.get("is_superuser") is not True:
            raise ValueError("المستخدم المميز يجب أن يكون is_superuser=True")
        return self._create(username, email, full_name, password, **extra)
