import os

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Role, User
from apps.auditlog.service import record


class Command(BaseCommand):
    help = "إنشاء أول مدير (sysadmin) مرة واحدة من متغيرات البيئة مع إلزام تغيير كلمة المرور"

    def handle(self, *args, **options):
        if User.objects.exists():
            raise CommandError("يوجد مستخدمون سابقاً؛ يُنشأ أول مدير مرة واحدة فقط.")
        username = os.environ.get("FIRST_ADMIN_USERNAME", "")
        email = os.environ.get("FIRST_ADMIN_EMAIL", "")
        full_name = os.environ.get("FIRST_ADMIN_FULL_NAME", "")
        password = os.environ.get("FIRST_ADMIN_PASSWORD", "")
        if not (username and email and full_name and password):
            raise CommandError("يجب ضبط FIRST_ADMIN_USERNAME وFIRST_ADMIN_EMAIL وFIRST_ADMIN_FULL_NAME وFIRST_ADMIN_PASSWORD.")
        from django.contrib.auth.password_validation import validate_password

        validate_password(password)
        sysadmin = Role.objects.filter(code="sysadmin").first()
        if sysadmin is None:
            raise CommandError("نفّذ seed_roles أولاً.")
        with transaction.atomic():
            user = User(username=username, email=email.lower(), full_name=full_name, role=sysadmin, must_change_password=True)
            user.set_password(password)
            user.save()
            # الحساب الوحيد المنشأ خارج مسار طلب الوصول يُسجَّل (ن-03، PRD A15)
            record("first_admin_created", username="system", object_type="User", object_id=user.id, target=username, role="sysadmin")
        self.stdout.write(self.style.SUCCESS(f"أُنشئ المدير الأول {username} بدور sysadmin وإلزام تغيير كلمة المرور عند أول دخول."))
