"""سحب صلاحيات من دور التطبيق في PostgreSQL، لهجرات الجداول المحمية (PRD D4) على نمط auditlog/0007.

المحفِّز يمنع UPDATE وDELETE صفاً صفاً ولا يرى TRUNCATE، وصاحب صلاحية TRIGGER يضيف محفِّزاً يعطّل الحماية؛ فيُسحبان هنا.
يُقرأ الدور من `POSTGRES_APP_USER` وقت الهجرة. وفي الإنتاج (`DEBUG=0`) يوقف غيابه الهجرة، وفي التطوير والاختبار لا أثر له.
"""
import os
import re

_ROLE_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def revoke_from_app_role(connection, privileges):
    """`privileges`: {الجدول: (الصلاحيات)}. يتحقق بعد السحب أن شيئاً منها لم يبقَ من طريق آخر."""
    if connection.vendor != "postgresql":
        return
    app_user = os.environ.get("POSTGRES_APP_USER", "")
    with connection.cursor() as cursor:
        if problem := _role_problem(connection, cursor, app_user):
            if os.environ.get("DEBUG", "0").strip().lower() not in ("1", "true", "yes"):
                raise RuntimeError(problem)
            return
        for table, revoked in privileges.items():
            name = connection.ops.quote_name(table)
            cursor.execute(f"REVOKE {', '.join(revoked)} ON TABLE public.{name} FROM {connection.ops.quote_name(app_user)}")
            for privilege in revoked:
                cursor.execute("SELECT has_table_privilege(%s, %s, %s)", [app_user, f"public.{name}", privilege])
                if cursor.fetchone()[0]:
                    raise RuntimeError(f"{table} still grants {privilege} to the app role")


def _role_problem(connection, cursor, app_user):
    if not _ROLE_NAME_RE.fullmatch(app_user):
        return "POSTGRES_APP_USER must be a valid role name in production"
    if app_user == connection.settings_dict.get("USER"):
        return "the runtime database user must differ from the migration administrator"
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [app_user])
    return None if cursor.fetchone() else "POSTGRES_APP_USER role does not exist"
