"""مشغّلات PostgreSQL تحمي السجل الرسمي للتقارير على مستوى قاعدة البيانات (ن-13).

حماية النماذج (save/delete/QuerySet.delete) تبقى في ORM، فيمكن تجاوزها بـ QuerySet.update() أو SQL مباشر.
هنا تُرفض في القاعدة نفسها:
- حذف نسخة تقرير أو تعديل حقولها الرسمية (البصمة بعد ضبطها، الملف، الرقم، التقرير، المنشئ، بصمة اللقطة، سبب التصحيح).
- حذف سجل توزيع أو تعديل أي من حقوله.
- تعديل اللقطة المعتمدة للتقرير أو بصمتها بعد كتابتها (م-36).
على غير PostgreSQL (SQLite في التطوير والاختبار) لا يفعل الترحيل شيئاً، مثل auditlog/0002.
"""
from django.db import migrations

VERSION_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION reports_version_immutable() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'reports_reportversion is append-only: DELETE blocked';
    END IF;
    IF (OLD.sha256 <> '' AND NEW.sha256 IS DISTINCT FROM OLD.sha256)
       OR NEW.file IS DISTINCT FROM OLD.file
       OR NEW.version_no IS DISTINCT FROM OLD.version_no
       OR NEW.report_id IS DISTINCT FROM OLD.report_id
       OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
       OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
       OR NEW.correction_reason IS DISTINCT FROM OLD.correction_reason THEN
        RAISE EXCEPTION 'reports_reportversion official fields are immutable';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

DISTRIBUTION_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION reports_distribution_immutable() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'reports_reportdistribution is append-only: DELETE blocked';
    END IF;
    IF NEW.version_id IS DISTINCT FROM OLD.version_id
       OR NEW.recipient_entity IS DISTINCT FROM OLD.recipient_entity
       OR NEW.distributed_on IS DISTINCT FROM OLD.distributed_on
       OR NEW.channel IS DISTINCT FROM OLD.channel
       OR NEW.distribution_password_encrypted IS DISTINCT FROM OLD.distribution_password_encrypted
       OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'reports_reportdistribution records are immutable';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

APPROVED_CONTENT_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION reports_approved_content_write_once() RETURNS trigger AS $$
BEGIN
    IF OLD.approved_content IS NOT NULL
       AND (NEW.approved_content IS DISTINCT FROM OLD.approved_content
            OR NEW.approved_content_sha256 IS DISTINCT FROM OLD.approved_content_sha256) THEN
        RAISE EXCEPTION 'reports_periodicreport approved content is write-once';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

TRIGGERS = (
    ("reports_version_immutable_trg", "BEFORE UPDATE OR DELETE ON reports_reportversion", "reports_version_immutable"),
    (
        "reports_distribution_immutable_trg",
        "BEFORE UPDATE OR DELETE ON reports_reportdistribution",
        "reports_distribution_immutable",
    ),
    (
        "reports_approved_content_write_once_trg",
        "BEFORE UPDATE ON reports_periodicreport",
        "reports_approved_content_write_once",
    ),
)


def create_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for function_sql in (VERSION_FUNCTION_SQL, DISTRIBUTION_FUNCTION_SQL, APPROVED_CONTENT_FUNCTION_SQL):
        schema_editor.execute(function_sql)
    for name, when, function in TRIGGERS:
        table = when.rsplit(" ON ", 1)[1]
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {name} ON {table};")
        schema_editor.execute(f"CREATE TRIGGER {name} {when} FOR EACH ROW EXECUTE FUNCTION {function}();")


def drop_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for name, when, _function in TRIGGERS:
        table = when.rsplit(" ON ", 1)[1]
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {name} ON {table};")
    for _name, _when, function in TRIGGERS:
        schema_editor.execute(f"DROP FUNCTION IF EXISTS {function}();")


class Migration(migrations.Migration):

    dependencies = [("reports", "0006_report_frozen_content")]

    operations = [
        migrations.RunPython(create_triggers, drop_triggers),
    ]
