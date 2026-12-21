from django.core import checks
from django.db import OperationalError, ProgrammingError

AUDIT_TABLE = "public.auditlog_auditevent"


def _connection_errors(connection):
    errors = []
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = current_user"
        )
        row = cursor.fetchone()
        if row is None:
            return [
                checks.Warning(
                    "تعذّر تحديد صلاحيات حساب قاعدة البيانات الحالي للتحقق من حصانة سجل التدقيق.",
                    id="auditlog.W001",
                )
            ]
        rolsuper, rolcreatedb, rolcreaterole = row
        if rolsuper:
            errors.append(
                checks.Error(
                    "حساب قاعدة البيانات الذي يشغّله التطبيق Superuser — يجب فصل دور تطبيق "
                    "محدود الصلاحيات عن حساب الإدارة وإلا سحبت حماية سجل التدقيق مفعولاً.",
                    id="auditlog.E001",
                )
            )
        if rolcreatedb or rolcreaterole:
            errors.append(
                checks.Warning(
                    "حساب قاعدة البيانات الذي يشغّله التطبيق يملك صلاحية إنشاء قواعد بيانات أو أدوار — "
                    "يُفضَّل حصره في صلاحيات التشغيل فقط.",
                    id="auditlog.W002",
                )
            )
        cursor.execute("SELECT to_regclass(%s)", [AUDIT_TABLE])
        if cursor.fetchone()[0] is None:
            return errors
        cursor.execute(
            "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = %s::regclass", [AUDIT_TABLE]
        )
        owner = cursor.fetchone()[0]
        if owner == connection.settings_dict["USER"]:
            errors.append(
                checks.Error(
                    "حساب قاعدة البيانات الذي يشغّله التطبيق مالك جدول سجل التدقيق — المالك يستطيع "
                    "إسقاط مُحفِِّز append-only وتعديل السجل؛ يجب أن يملك حساب الإدارة/الترحيلات الجدول.",
                    id="auditlog.E002",
                )
            )
        cursor.execute(
            "SELECT has_table_privilege(current_user, %s, 'UPDATE'), "
            "has_table_privilege(current_user, %s, 'DELETE')",
            [AUDIT_TABLE, AUDIT_TABLE],
        )
        can_update, can_delete = cursor.fetchone()
        if can_update or can_delete:
            errors.append(
                checks.Error(
                    "حساب قاعدة البيانات الذي يشغّله التطبيق يملك صلاحية UPDATE أو DELETE على جدول "
                    "سجل التدقيق — يجب سحبهما ليظل السجل append-only حتى لو أُسقط المُحفِِّز.",
                    id="auditlog.E003",
                )
            )
    return errors


@checks.register(checks.Tags.database, deploy=True)
def check_audit_log_db_privileges(app_configs=None, **kwargs):
    from django.db import connections

    errors = []
    for alias in kwargs.get("databases") or ["default"]:
        connection = connections[alias]
        if connection.vendor != "postgresql":
            continue
        try:
            errors.extend(_connection_errors(connection))
        except (OperationalError, ProgrammingError):
            errors.append(
                checks.Warning(
                    "تعذّر التحقق من صلاحيات حساب التطبيق على قاعدة البيانات «%s» — "
                    "شغّل scripts/verify_db_privileges.sh للتثبّت اليدوي." % alias,
                    id="auditlog.W003",
                )
            )
    return errors


@checks.register(checks.Tags.database, deploy=True)
def check_audit_log_requires_postgresql(app_configs=None, **kwargs):
    """حماية سجل التدقيق (المُحفِّز append-only وسحب الصلاحيات) لا توجد إلا على PostgreSQL (م-07)."""
    from django.db import connections

    if connections["default"].vendor == "postgresql":
        return []
    return [
        checks.Warning(
            "قاعدة البيانات ليست PostgreSQL — حماية سجل التدقيق (append-only وسحب الصلاحيات) غير مفعّلة؛ "
            "اضبط POSTGRES_HOST في الإنتاج.",
            id="auditlog.W004",
        )
    ]
