from io import BytesIO
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from apps.reports import importer
from apps.reports.models import ReportImportBatch


def _batch_or_error(batch_id):
    try:
        return ReportImportBatch.objects.filter(pk=UUID(str(batch_id))).first()
    except ValueError:
        raise CommandError("الدفع غير موجود.")


class _NamedBuffer:
    """ملف مسمى فوق مخزن في الذاكرة: read(size) وseek حقيقيان حتى يُحفظ أصل الملف كاملاً."""

    def __init__(self, name, payload):
        self.name = name
        self._buffer = BytesIO(payload)

    def read(self, size=-1):
        return self._buffer.read(size)

    def seek(self, pos):
        return self._buffer.seek(pos)


class Command(BaseCommand):
    help = "ترحيل الملاحظات التاريخية وحالاتها وإغلاقاتها من قالب XLSX/CSV — معاينة إلزامية ثم التزام صريح (س13.10)"

    def add_arguments(self, parser):
        parser.add_argument("--template", choices=["xlsx", "csv"], help="توليد قالب قياسي في المسار المعطى بـ --out")
        parser.add_argument("--out", help="مسار حفظ القالب")
        parser.add_argument("--preview", help="مسار ملف XLSX/CSV للمعاينة دون أي كتابة على الملاحظات")
        parser.add_argument("--commit", help="معرّف دفعة مُعايَنة للالتزام النهائي")
        parser.add_argument("--reject", help="معرّف دفعة مُعايَنة للرفض")
        parser.add_argument("--user", help="اسم المستخدم المنفِّذ (إلزامي للمعاينة/الالتزام/الرفض)")

    def handle(self, *args, **options):
        user = None
        if options.get("user"):
            from apps.accounts.models import User

            user = User.objects.filter(username=options["user"]).first()
            if user is None:
                raise CommandError("المستخدم غير موجود.")
        if options["template"]:
            if not options["out"]:
                raise CommandError("--out مطلوب مع --template")
            path = importer.write_template(options["out"], options["template"])
            self.stdout.write(self.style.SUCCESS(f"تم توليد القالب: {path}"))
            return
        if options["preview"]:
            if user is None:
                raise CommandError("--user مطلوب للمعاينة")
            with open(options["preview"], "rb") as handle:
                payload = handle.read()
            batch, parsed = importer.preview_batch(_NamedBuffer(options["preview"], payload), user)
            self.stdout.write(f"الصفوف: {batch.rows_total} — سليمة: {batch.rows_ok} — فاشلة: {batch.rows_failed}")
            for item in parsed:
                if item["errors"]:
                    self.stdout.write(self.style.ERROR(f"صف {item['row_index']} ({item['source_key']}): " + " | ".join(item["errors"])))
            self.stdout.write(self.style.SUCCESS(f"معرّف الدفعة للالتزام: {batch.pk}"))
            return
        if options["commit"]:
            if user is None:
                raise CommandError("--user مطلوب للالتزام")
            batch = _batch_or_error(options["commit"])
            if batch is None:
                raise CommandError("الدفع غير موجود.")
            created, updated = importer.commit_batch(batch, user)
            self.stdout.write(self.style.SUCCESS(f"التِزم الدفعة: أُنشئ {created} — حُدِّث {updated}"))
            return
        if options["reject"]:
            if user is None:
                raise CommandError("--user مطلوب للرفض")
            batch = _batch_or_error(options["reject"])
            if batch is None:
                raise CommandError("الدفع غير موجود.")
            importer.reject_batch(batch, user)
            self.stdout.write(self.style.SUCCESS("رُفِضت الدفعة."))
            return
        raise CommandError("حدّد --template أو --preview أو --commit أو --reject")
