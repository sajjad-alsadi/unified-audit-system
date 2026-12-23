"""حماية سجل البريد في القاعدة نفسها (docs/specs/correspondence.md §4 و§4.1 و§5.1 و§9 و§14).

حماية النماذج يتجاوزها SQL مباشر، فتُرفض هنا على نمط reports/0007. والشرط وجود الرقم في الصف القديم لا حالته،
فلا ينفع إرجاع الحالة أولاً ثم تغيير المحتوى:
- القيد المرقّم: لا يُحذف، ولا يتغير منه إلا ما يغيّره التطبيق، وحالته على مسارها.
- الملف وسحبه: لا تعديل ولا حذف. وأصل الكتاب ومرفقاته من محتواه، فلا يُضاف إليها ولا يُسحب منها بعد ترقيمه؛
  والنسخة الموقّعة وحدها تُضاف بعده وتُسحب، وقيد التقرير لا يحمل غيرها (§12.1).
- العدّاد بعد أول منح: خطوة واحدة إلى الأمام فقط، بلا حذف ولا تغيير افتتاح. رجوعه يعيد منح رقم مُنح أو يوقف
  السجل عند القيد الفريد، وقفزه يترك أرقاماً لا قيد لها. وقبل أول منح يبقى الافتتاح قابلاً للتصحيح (§4).
وTRUNCATE لا يراه محفِّز الصف، فتُسحب صلاحيته من دور التطبيق.

القوائم منسوخة من النموذج عند كتابة الهجرة، واختبار يحرس اتفاقهما. وعلى غير PostgreSQL لا يعمل من هذا إلا قيد السنة.
"""
from django.db import migrations, models

from apps.core.app_role import revoke_from_app_role

FROZEN = (
    "id",
    "direction",
    "kind",
    "year",
    "number",
    "dated_on",
    "issuer",
    "addressee",
    "signatory_id",
    "signatory_name",
    "signatory_title",
    "report_id",
    "created_by_id",
    "created_at",
    "submitted_by_id",
    "submitted_at",
    "review_requested_from_id",
    "reviewed_by_id",
    "reviewed_at",
    "review_fingerprint",
    "return_reason",
    "approved_by_id",
    "approved_at",
)
FROZEN_OUTGOING = (
    "subject",
    "party_type",
    "party_entity_id",
    "party_name",
    "party_unit",
    "their_number",
    "their_date",
    "received_on",
    "received_via",
    "notes",
    "no_file_reason",
    "closed_by_id",
    "closed_at",
    "close_reason",
)
FROZEN_INCOMING = ("cancelled_by_id", "cancelled_at", "cancelled_reason")
TRANSITIONS = {
    "approved": ("issued", "cancelled"),
    "issued": (),
    "cancelled": (),
    "registered": ("closed",),
    "closed": ("registered",),
}


def _changed(columns):
    return "\n            OR ".join(f"NEW.{column} IS DISTINCT FROM OLD.{column}" for column in columns)


_MOVES = ", ".join(f"('{old}', '{new}')" for old, allowed in TRANSITIONS.items() for new in allowed)

# search_path ثابت: جدول مؤقت باسم جدول السجل لا يخدع المحفِّز
ENTRY_FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION correspondence_entry_numbered() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.number IS NOT NULL THEN
            RAISE EXCEPTION 'correspondence_entry numbered entry: DELETE blocked';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.number IS NULL THEN
        RETURN NEW;
    END IF;
    IF {_changed(FROZEN)}
       OR (OLD.kind = 'report' AND NEW.engagement_id IS DISTINCT FROM OLD.engagement_id)
       OR (OLD.direction = 'outgoing' AND (
            {_changed(FROZEN_OUTGOING)}))
       OR (OLD.direction = 'incoming' AND (
            {_changed(FROZEN_INCOMING)})) THEN
        RAISE EXCEPTION 'correspondence_entry numbered entry is immutable';
    END IF;
    IF NEW.status <> OLD.status AND (OLD.status, NEW.status) NOT IN ({_MOVES}) THEN
        RAISE EXCEPTION 'correspondence_entry numbered entry: status change blocked';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp;
"""

APPEND_ONLY_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION correspondence_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '%% is append-only: %% blocked', TG_TABLE_NAME, TG_OP;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp;
"""

# قفل صف القيد يجعل الإدراج ينتظر ترقيماً جارياً ثم يرى نتيجته؛ والخدمات تمسكه قبل أول ملف، فلا قفل جديد عليها.
# وما لا يُرى يُرفض: مفاتيح Django مؤجلة إلى نهاية المعاملة، فقد يظهر عندها قيد رُقّم.
CONTENT_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION correspondence_letter_content_frozen() RETURNS trigger AS $$
DECLARE
    target uuid;
    file_role text;
    entry_direction text;
    entry_number integer;
BEGIN
    IF TG_TABLE_NAME = 'correspondence_entryfile' THEN
        target := NEW.entry_id;
        file_role := NEW.role;
    ELSE
        SELECT entry_id, role INTO target, file_role FROM public.correspondence_entryfile WHERE id = NEW.file_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION '%%: file not found', TG_TABLE_NAME;
        END IF;
    END IF;
    IF file_role = 'signed' THEN
        RETURN NEW;
    END IF;
    SELECT direction, number INTO entry_direction, entry_number
        FROM public.correspondence_entry WHERE id = target FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION '%%: entry not found', TG_TABLE_NAME;
    END IF;
    IF entry_direction = 'outgoing' AND entry_number IS NOT NULL THEN
        RAISE EXCEPTION '%%: content of a numbered letter is immutable', TG_TABLE_NAME;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp;
"""

COUNTER_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION correspondence_counter_forward_only() RETURNS trigger AS $$
BEGIN
    IF OLD.last_number <> COALESCE(OLD.opening_number, 0)
       OR EXISTS (SELECT 1 FROM public.correspondence_entry
                  WHERE year = OLD.year AND direction = OLD.direction AND number IS NOT NULL) THEN
        IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'correspondence_registercounter has granted numbers: DELETE blocked';
        END IF;
        IF NEW.id IS DISTINCT FROM OLD.id
           OR NEW.year IS DISTINCT FROM OLD.year
           OR NEW.direction IS DISTINCT FROM OLD.direction
           OR NEW.opening_number IS DISTINCT FROM OLD.opening_number
           OR NEW.opened_by_id IS DISTINCT FROM OLD.opened_by_id
           OR NEW.opened_at IS DISTINCT FROM OLD.opened_at
           OR NEW.last_number NOT IN (OLD.last_number, OLD.last_number + 1) THEN
            RAISE EXCEPTION 'correspondence_registercounter has granted numbers: only the next number is allowed';
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp;
"""

_CHANGE, _INSERT = "UPDATE OR DELETE", "INSERT"
TRIGGERS = (
    ("correspondence_entry_numbered_trg", _CHANGE, "correspondence_entry", "correspondence_entry_numbered"),
    ("correspondence_entryfile_append_only_trg", _CHANGE, "correspondence_entryfile", "correspondence_append_only"),
    ("correspondence_entryfile_content_trg", _INSERT, "correspondence_entryfile", "correspondence_letter_content_frozen"),
    ("correspondence_filewithdrawal_append_only_trg", _CHANGE, "correspondence_filewithdrawal", "correspondence_append_only"),
    ("correspondence_filewithdrawal_content_trg", _INSERT, "correspondence_filewithdrawal", "correspondence_letter_content_frozen"),
    ("correspondence_counter_forward_only_trg", _CHANGE, "correspondence_registercounter", "correspondence_counter_forward_only"),
)
_NEVER_CHANGED = ("UPDATE", "DELETE", "TRUNCATE", "TRIGGER")
_NEVER_DELETED = ("DELETE", "TRUNCATE", "TRIGGER")
REVOKED = {
    "correspondence_entry": _NEVER_DELETED,
    "correspondence_entryfile": _NEVER_CHANGED,
    "correspondence_filewithdrawal": _NEVER_CHANGED,
    # من شارك في الإعداد لا يُمحى (§5.2)، وعليه يقوم فصل المهام عند الاعتماد
    "correspondence_entryparticipant": _NEVER_CHANGED,
    "correspondence_registercounter": _NEVER_DELETED,
}


def create_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for function_sql in (ENTRY_FUNCTION_SQL, APPEND_ONLY_FUNCTION_SQL, CONTENT_FUNCTION_SQL, COUNTER_FUNCTION_SQL):
        schema_editor.execute(function_sql)
    for name, event, table, function in TRIGGERS:
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {name} ON {table};")
        schema_editor.execute(
            f"CREATE TRIGGER {name} BEFORE {event} ON {table} FOR EACH ROW EXECUTE FUNCTION {function}();"
        )


def drop_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for name, _event, table, _function in TRIGGERS:
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {name} ON {table};")
    for function in {function for *_rest, function in TRIGGERS}:
        schema_editor.execute(f"DROP FUNCTION IF EXISTS {function}();")


def restrict_app_role(apps, schema_editor):
    revoke_from_app_role(schema_editor.connection, REVOKED)


class Migration(migrations.Migration):

    dependencies = [("correspondence", "0002_entry_reopen_reason")]

    operations = [
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(("dated_on__isnull", True), ("dated_on__year", models.F("year")), _connector="OR"),
                name="chk_correspondence_year_of_date",
            ),
        ),
        migrations.RunPython(create_triggers, drop_triggers),
        # لا تُعاد الصلاحيات عند التراجع، كما في auditlog/0007: لا كود سابق يحتاجها
        migrations.RunPython(restrict_app_role, migrations.RunPython.noop),
    ]
