from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record
from apps.notifications.service import notify_security


class Command(BaseCommand):
    help = (
        "يستعيد الحسابات التي عطّلها زر التعطيل القديم المعيب (الذي ضبط is_deleted=True مع is_active=False). "
        "الشرط صارم: is_deleted=True وis_active=False مع وجود حدث تدقيق user_deactivated للسجل نفسه؛ "
        "أي حذف منطقي حقيقي بلا هذا الدليل لا يُمس. الافتراضي عرض جاف (dry-run) بلا تغيير، والتطبيق الفعلي بـ --apply."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="تنفيذ الاستعادة فعلياً؛ بلا هذا الراية يُعرض المتأثرون فقط بلا أي تغيير.",
        )

    @staticmethod
    def _affected():
        affected_ids = set(
            AuditEvent.objects.filter(
                event_code="user_deactivated",
                object_type="User",
            ).values_list("object_id", flat=True)
        )
        return [
            user
            for user in User.objects.filter(is_deleted=True, is_active=False)
            if str(user.id) in affected_ids
        ]

    def handle(self, *args, **options):
        affected = self._affected()
        if not affected:
            self.stdout.write(self.style.SUCCESS("لا توجد سجلات متأثرة بالخلل القديم."))
            return
        for user in affected:
            self.stdout.write(f"- {user.username} ({user.id})")
        if not options["apply"]:
            self.stdout.write(self.style.WARNING(f"عرض جاف: {len(affected)} سجلاً متأثراً؛ أضف --apply للاستعادة الفعلية."))
            return
        restored = 0
        for user in affected:
            with transaction.atomic():
                user.is_active = True
                user.is_deleted = False
                user.save(update_fields=["is_active", "is_deleted"])
                record(
                    "user_restored",
                    username="system",
                    object_type="User",
                    object_id=user.id,
                    target=user.username,
                )
                notify_security(target_user=user, detail="user_restored")
            restored += 1
            self.stdout.write(self.style.SUCCESS(f"استُعيد: {user.username}"))
        self.stdout.write(self.style.SUCCESS(f"اكتملت الاستعادة: {restored} حساباً."))


__all__ = ["Command"]
