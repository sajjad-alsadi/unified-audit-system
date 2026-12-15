from django.core.management.base import BaseCommand

from apps.notifications import scan
from apps.ops.service import record_status


class Command(BaseCommand):
    help = "المحرِّك الدوري للتنبيهات (B4): التذكيرات والتأخيرات 30/60/90 والمهام المتأخرة واقتراب موعد التدقيق وإعادة إرسال البريد المعلَّق."

    def handle(self, *args, **options):
        try:
            created, retried = scan.run_scan()
        except Exception as exc:
            record_status(
                "notifications_scan",
                "failed",
                source="manage.py notifications_scan",
                detail=f"error={exc}"[:255],
            )
            raise
        record_status(
            "notifications_scan",
            "ok",
            source="manage.py notifications_scan",
            detail=f"created={len(created)} emails_retried={retried}",
        )
        self.stdout.write(
            self.style.SUCCESS(f"notifications_scan: created={len(created)} emails_retried={retried}")
        )
