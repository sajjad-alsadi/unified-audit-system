from django.core.management.base import BaseCommand

from apps.notifications import scan


class Command(BaseCommand):
    help = "المحرّك الدوري للتنبيهات (B4): التذكيرات والتأخيرات 30/60/90 والمهام المتأخرة واقتراب موعد التدقيق وإعادة إرسال البريد المعلَّق."

    def handle(self, *args, **options):
        created, retried = scan.run_scan()
        self.stdout.write(
            self.style.SUCCESS(f"notifications_scan: created={len(created)} emails_retried={retried}")
        )
