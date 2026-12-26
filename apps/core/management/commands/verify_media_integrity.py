import hashlib

from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError

from apps.correspondence.models import EntryFile
from apps.responses.models import ResponseAttachment
from apps.workpapers.models import EvidenceFile

CHUNK_BYTES = 1024 * 1024


class Command(BaseCommand):
    help = (
        "التحقق من سلامة الأدلة المرفوعة: مطابقة SHA-256 لكل ملف أدلة ومرفق وملف سجل بريد "
        "مع القيمة المخزنة في قاعدة البيانات، بما فيها الصفوف الملغاة منطقيًا والملفات المسحوبة. "
        "للقراءة فقط؛ يفشل برمز خروج 1 عند أي ملف مفقود أو معدَّل."
    )

    def handle(self, *args, **options):
        problems = []
        evidence_count = self._verify(
            EvidenceFile.objects.all(), problems, kind="evidence"
        )
        attachment_count = self._verify(
            ResponseAttachment.objects.all(), problems, kind="attachment"
        )
        correspondence_count = self._verify(
            EntryFile.objects.all(), problems, kind="correspondence"
        )
        if problems:
            shown = problems[:20]
            listing = "\n".join(shown)
            if len(problems) > len(shown):
                listing += f"\n... و{len(problems) - len(shown)} مشكلة أخرى"
            raise CommandError(
                f"verify_media_integrity: فشل التحقق ({len(problems)} مشكلة):\n{listing}"
            )
        total = evidence_count + attachment_count + correspondence_count
        self.stdout.write(
            self.style.SUCCESS(
                f"verify_media_integrity: OK ({total} files verified: "
                f"evidence={evidence_count}, attachments={attachment_count}, correspondence={correspondence_count})"
            )
        )

    def _verify(self, queryset, problems, *, kind):
        verified = 0
        for row in queryset.iterator(chunk_size=500):
            label = f"{kind} id={row.pk} file={row.file.name}"
            if not default_storage.exists(row.file.name):
                problems.append(f"missing: {label}")
                continue
            digest = hashlib.sha256()
            with default_storage.open(row.file.name, "rb") as handle:
                for chunk in handle.chunks(CHUNK_BYTES):
                    digest.update(chunk)
            if digest.hexdigest() != row.sha256:
                problems.append(f"sha256 mismatch: {label}")
                continue
            verified += 1
        return verified
