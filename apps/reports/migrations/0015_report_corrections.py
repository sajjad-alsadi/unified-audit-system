"""طلب تصحيح التقرير واعتماده، وحمايته في القاعدة (PRD 9.3؛ docs/specs/reporting.md §2.8).

القيود في القاعدتين، والمحفِّز على PostgreSQL وحده: يبدأ الطلب معلّقاً، ويُقرَّر مرة واحدة، ولا يُحذف، ولا يُعتمد إلا بنسخته
التي صدرت بعده. تصحيحات ما قبل 0.31.0 تبقى نسخاً بلا طلب. وللتراجع يُفحص المانع أولاً: آخر عملية أول ما يُنفَّذ.
"""
import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

from apps.core.app_role import revoke_from_app_role

TABLE, FUNCTION, TRIGGER = "reports_reportcorrection", "reports_correction_decided_once", "reports_correction_decided_once_trg"
SUBMITTED = ("id", "report_id", "reason", "submitted_by_id", "submitted_at", "content", "content_sha256", "base_version_no")
REVOKED = {TABLE: ("DELETE", "TRUNCATE", "TRIGGER")}

FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION {FUNCTION}() RETURNS trigger AS $$
DECLARE
    latest integer;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION '{TABLE} rows are kept: DELETE blocked';
    END IF;
    SELECT coalesce(max(version_no), 0) INTO latest FROM public.reports_reportversion WHERE report_id = NEW.report_id;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'pending' OR NEW.decided_by_id IS NOT NULL OR NEW.decided_at IS NOT NULL
           OR NEW.rejection_reason <> '' OR NEW.version_id IS NOT NULL THEN
            RAISE EXCEPTION '{TABLE}: a correction starts pending, without a decision';
        END IF;
        IF NEW.base_version_no <> latest THEN
            RAISE EXCEPTION '{TABLE}: base_version_no is the latest version at submission';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'pending' THEN
        RAISE EXCEPTION '{TABLE}: a decided correction never changes';
    END IF;
    IF {" OR ".join(f"NEW.{column} IS DISTINCT FROM OLD.{column}" for column in SUBMITTED)} THEN
        RAISE EXCEPTION '{TABLE}: what was submitted never changes';
    END IF;
    IF NEW.status NOT IN ('approved', 'rejected', 'withdrawn') OR NEW.decided_by_id IS NULL OR NEW.decided_at IS NULL THEN
        RAISE EXCEPTION '{TABLE}: a pending correction changes only by its decision';
    END IF;
    IF (NEW.decided_by_id = OLD.submitted_by_id) <> (NEW.status = 'withdrawn') THEN
        RAISE EXCEPTION '{TABLE}: only the submitter withdraws, and only others approve or reject';
    END IF;
    IF (btrim(NEW.rejection_reason) <> '') <> (NEW.status = 'rejected') THEN
        RAISE EXCEPTION '{TABLE}: a rejection, and nothing else, has a rejection reason';
    END IF;
    IF NEW.status <> 'approved' THEN
        IF NEW.version_id IS NOT NULL THEN
            RAISE EXCEPTION '{TABLE}: only an approved correction has a version';
        END IF;
    ELSIF NOT EXISTS (
        SELECT 1 FROM public.reports_reportversion
        WHERE id = NEW.version_id AND report_id = NEW.report_id AND correction_reason = NEW.reason AND NOT is_watermarked
          AND version_no > OLD.base_version_no AND version_no = latest
    ) THEN
        RAISE EXCEPTION '{TABLE}: an approval needs the version it issued';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp;
"""


def create_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(FUNCTION_SQL)
    schema_editor.execute(
        f"CREATE TRIGGER {TRIGGER} BEFORE INSERT OR UPDATE OR DELETE ON {TABLE} FOR EACH ROW EXECUTE FUNCTION {FUNCTION}();"
    )


def drop_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {TABLE};")
    schema_editor.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}();")


def restrict_app_role(apps, schema_editor):
    revoke_from_app_role(schema_editor.connection, REVOKED)


def refuse_if_used(apps, schema_editor):
    if apps.get_model("reports", "ReportCorrection").objects.exists():
        raise RuntimeError(
            "لا يُتراجع عن reports/0015: في النظام طلبات تصحيح تقارير بمحتواها ومن قرّر فيها، والتراجع يمحوها. "
            "استعد القاعدة وملفاتها معاً من نسخة احتياطية."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("reports", "0014_report_template_family"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ReportCorrection",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("reason", models.TextField()),
                ("submitted_at", models.DateTimeField(auto_now_add=True)),
                ("content", models.JSONField()),
                ("content_sha256", models.CharField(max_length=64)),
                ("base_version_no", models.PositiveIntegerField()),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "ينتظر الاعتماد"),
                            ("approved", "معتمد"),
                            ("rejected", "مرفوض"),
                            ("withdrawn", "مسحوب"),
                        ],
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                ("rejection_reason", models.TextField(blank=True)),
                (
                    "decided_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "report",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="corrections",
                        to="reports.periodicreport",
                    ),
                ),
                (
                    "submitted_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "version",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="correction",
                        to="reports.reportversion",
                    ),
                ),
            ],
            options={
                "ordering": ["-submitted_at"],
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("status", "pending")),
                        fields=("report",),
                        name="uniq_pending_report_correction",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("reason", ""), _negated=True),
                        name="chk_report_correction_reason",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("decided_at", None),
                                ("decided_by", None),
                                ("rejection_reason", ""),
                                ("status", "pending"),
                                ("version", None),
                            ),
                            models.Q(
                                ("decided_at__isnull", False),
                                ("decided_by__isnull", False),
                                models.Q(
                                    models.Q(
                                        ("rejection_reason", ""),
                                        ("status", "approved"),
                                        ("version__isnull", False),
                                        models.Q(
                                            ("decided_by", models.F("submitted_by")),
                                            _negated=True,
                                        ),
                                    ),
                                    models.Q(
                                        ("status", "rejected"),
                                        ("version", None),
                                        models.Q(
                                            ("rejection_reason", ""), _negated=True
                                        ),
                                        models.Q(
                                            ("decided_by", models.F("submitted_by")),
                                            _negated=True,
                                        ),
                                    ),
                                    models.Q(
                                        ("decided_by", models.F("submitted_by")),
                                        ("rejection_reason", ""),
                                        ("status", "withdrawn"),
                                        ("version", None),
                                    ),
                                    _connector="OR",
                                ),
                            ),
                            _connector="OR",
                        ),
                        name="chk_report_correction_decision",
                    ),
                ],
            },
        ),
        migrations.RunPython(create_trigger, drop_trigger),
        # لا تُعاد الصلاحيات عند التراجع، كما في 0013
        migrations.RunPython(restrict_app_role, migrations.RunPython.noop),
        migrations.RunPython(migrations.RunPython.noop, refuse_if_used),
    ]
