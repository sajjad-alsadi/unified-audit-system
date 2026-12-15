from django.core.management.base import BaseCommand, CommandError

from apps.ops.models import OpsStatus
from apps.ops.service import record_status


class Command(BaseCommand):
    help = (
        "تسجيل الحالة التشغيلية لمكوِّن معروف (M6 PR 2): يكتب صفًا واحدًا لكل مكوِّن "
        "مع حدث تدقيق. يرفض المكوِّنات غير المعروفة والحالات غير الصالحة."
    )

    def add_arguments(self, parser):
        parser.add_argument("--component", required=True)
        parser.add_argument("--status", required=True)
        parser.add_argument("--source", required=True)
        parser.add_argument("--detail", default="")

    def handle(self, *args, **options):
        component = options["component"]
        status = options["status"]
        if component not in OpsStatus.Component.values:
            raise CommandError(
                f"مكوِّن غير معروف: {component}. المسموح: {', '.join(OpsStatus.Component.values)}"
            )
        if status not in OpsStatus.Status.values:
            raise CommandError(
                f"حالة غير صالحة: {status}. المسموح: {', '.join(OpsStatus.Status.values)}"
            )
        row = record_status(
            component, status, source=options["source"], detail=options["detail"]
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"record_ops_status: {row.component} = {row.status} (المصدر: {row.source})"
            )
        )
