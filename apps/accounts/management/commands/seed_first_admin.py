import os

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from apps.accounts.models import User
from apps.accounts.models import Role


class Command(BaseCommand):
    help = "إنشاء أول مدير (head) مرة واحدة من متغيرات البيئة مع إلزام تغيير كلمة المرور"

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
        head = Role.objects.filter(code="head").first()
        if head is None:
            raise CommandError("نفّذ seed_roles أولاً.")
        user = User(username=username, email=email.lower(), full_name=full_name, role=head, must_change_password=True)
        user.set_password(password)
        user.save()
        self.stdout.write(self.style.SUCCESS(f"أُنشئ المدير الأول {username} بدور head وإلزام تغيير كلمة المرور عند أول دخول."))
