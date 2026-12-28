import importlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

REPO_ROOT = Path(__file__).resolve().parent.parent


def read_script(relative):
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


class CreateAppRoleScriptTests(SimpleTestCase):
    def run_with_fake_psql(self, app_user="audit_app", app_password="p@ss'word\\with\"quotes;$HOME"):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args_file = root / "args"
            sql_file = root / "sql"
            fake_psql = root / "psql"
            fake_psql.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$@\" > \"$CAPTURE_ARGS\"\n"
                "cat > \"$CAPTURE_SQL\"\n",
                encoding="utf-8",
            )
            fake_psql.chmod(0o755)
            env = os.environ.copy()
            env.update(
                {
                    "PATH": f"{root}{os.pathsep}{env['PATH']}",
                    "POSTGRES_USER": "audit_admin",
                    "POSTGRES_DB": "audit_system",
                    "POSTGRES_APP_USER": app_user,
                    "POSTGRES_APP_PASSWORD": app_password,
                    "CAPTURE_ARGS": str(args_file),
                    "CAPTURE_SQL": str(sql_file),
                }
            )
            result = subprocess.run(
                ["sh", str(REPO_ROOT / "deploy/postgres/init/01-create-app-role.sh")],
                capture_output=True,
                text=True,
                env=env,
            )
            args = args_file.read_text(encoding="utf-8") if args_file.exists() else ""
            sql = sql_file.read_text(encoding="utf-8") if sql_file.exists() else ""
            return result, args, sql, app_password

    def test_password_is_not_in_argv_or_interpolated_sql(self):
        result, args, sql, password = self.run_with_fake_psql()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(password, args)
        self.assertNotIn(password, sql)
        self.assertIn("\\getenv app_password POSTGRES_APP_PASSWORD", sql)
        self.assertIn("PASSWORD :'app_password'", sql)
        self.assertIn('CREATE ROLE :"app_user"', sql)

    def test_invalid_role_name_is_rejected_before_psql(self):
        result, args, sql, _ = self.run_with_fake_psql(app_user='bad";DROP ROLE x;--')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("POSTGRES_APP_USER", result.stderr)
        self.assertEqual(args, "")
        self.assertEqual(sql, "")


class SqlInterpolationGuardsTests(SimpleTestCase):
    def test_privilege_verifier_uses_psql_literals(self):
        script = read_script("scripts/verify_db_privileges.sh")
        self.assertIn(":'app_user'", script)
        self.assertNotIn("rolname = '$APP_USER'", script)
        self.assertNotIn("has_table_privilege('$APP_USER'", script)
        self.assertIn("TRUNCATE", script)
        self.assertIn("TRIGGER", script)
        self.assertIn("ON_ERROR_STOP=1", script)
        self.assertIn("BEGIN; TRUNCATE auditlog_auditevent; ROLLBACK;", script)

    def test_privilege_verifier_rejects_invalid_role_name(self):
        env = os.environ.copy()
        env["POSTGRES_APP_USER"] = 'bad";DROP ROLE x;--'
        result = subprocess.run(
            ["sh", str(REPO_ROOT / "scripts/verify_db_privileges.sh")],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("POSTGRES_APP_USER", result.stderr)

    def test_restore_script_uses_identifiers_instead_of_heredoc_interpolation(self):
        script = read_script("scripts/restore_test.sh")
        self.assertIn("\\getenv restore_owner RESTORE_OWNER", script)
        self.assertIn("\\getenv restore_app_user RESTORE_APP_USER", script)
        self.assertIn("format('CREATE ROLE %I NOLOGIN'", script)
        self.assertNotIn("rolname = '$RESTORE_OWNER'", script)
        self.assertNotIn('CREATE ROLE "$RESTORE_OWNER"', script)
        self.assertNotIn('CREATE ROLE "$RESTORE_APP_USER"', script)
        self.assertNotIn("VERIFY_ARGS", script)

    def test_restore_script_rejects_invalid_role_before_backup_processing(self):
        with tempfile.TemporaryDirectory() as directory:
            fake_docker = Path(directory) / "docker"
            fake_docker.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_docker.chmod(0o755)
            env = os.environ.copy()
            env.update(
                {
                    "PATH": f"{directory}{os.pathsep}{env['PATH']}",
                    "RESTORE_OWNER": 'bad";DROP ROLE x;--',
                    "RESTORE_APP_USER": "audit_app",
                    "BACKUP_DIR": "/definitely/missing/uas-backup",
                }
            )
            result = subprocess.run(
                ["sh", str(REPO_ROOT / "scripts/restore_test.sh")],
                capture_output=True,
                text=True,
                env=env,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("RESTORE_OWNER", result.stderr)
        self.assertNotIn("مجلد النسخ", result.stderr)


FAKE_PSQL_DOCKER = r"""#!/bin/sh
# يحاكي psql كما يعمل فعلاً: متغيرات :'name' لا تُستبدل داخل -c (خطأ صياغة)، والقيم المنطقية
# المدمجة بـ || تُطبع true/false لا t/f.
while [ "$1" != "psql" ]; do shift; done
shift
sql=""; user=""
while [ $# -gt 0 ]; do
  case "$1" in
    -c) sql="$2"; case "$sql" in *":'"*) echo "ERROR:  syntax error at or near \":\"" >&2; exit 1;; esac; shift 2;;
    -U) user="$2"; shift 2;;
    *) shift;;
  esac
done
[ -n "$sql" ] || sql="$(cat)"
case "$sql" in
  *rolsuper*) echo "f";;
  *relowner*) echo "audit_admin";;
  *"'public.$FAKE_GRANTED_TABLE'"*) echo "t";;
  *has_table_privilege*"'public."*) echo "f";;
  *has_table_privilege*) echo "true,false,false,false,false";;
  *pg_trigger*) echo "1";;
  *) [ "$user" = "audit_app" ] && exit 1; echo ok;;
esac
"""


class VerifyDbPrivilegesBehaviourTests(SimpleTestCase):
    def verify(self, granted_table="none"):
        with tempfile.TemporaryDirectory() as directory:
            fake_docker = Path(directory) / "docker"
            fake_docker.write_text(FAKE_PSQL_DOCKER, encoding="utf-8")
            fake_docker.chmod(0o755)
            env = os.environ.copy()
            env.update(
                {
                    "PATH": f"{directory}{os.pathsep}{env['PATH']}",
                    "POSTGRES_USER": "audit_admin",
                    "POSTGRES_APP_USER": "audit_app",
                    "POSTGRES_DB": "audit_system",
                    "FAKE_GRANTED_TABLE": granted_table,
                }
            )
            return subprocess.run(
                ["sh", str(REPO_ROOT / "scripts/verify_db_privileges.sh")],
                capture_output=True,
                text=True,
                env=env,
            )

    def test_verifier_passes_against_psql_semantics_for_a_restricted_role(self):
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_manual_restore_repair_revokes_everything_the_verifier_checks(self):
        guide = read_script("docs/deployment.md").split("#### الاستعادة اليدوية", 1)[1].split("### 3.9", 1)[0]
        revoked = {}
        for privileges, tables in re.findall(r'^REVOKE (.+) ON (.+) FROM :"app_user";$', guide, re.MULTILINE):
            revoked |= {table: set(privileges.split(", ")) for table in tables.split(", ")}
        listed = read_script("scripts/verify_db_privileges.sh").split('REVOKED="', 1)[1].split('"', 1)[0].split()
        expected = {table: set(privileges.split(",")) for table, privileges in (item.split(":") for item in listed)}
        expected["auditlog_auditevent"] = {"UPDATE", "DELETE", "TRUNCATE", "TRIGGER"}
        self.assertEqual(revoked, expected)

    def test_the_rollback_repair_names_only_a_table_that_older_releases_have(self):
        """نسخة ما قبل 0.27.0 بلا جداول سجل البريد: تسمية أحدها تُفشل السحب كله ويبقى سجل التدقيق قابلاً للتعديل."""
        guide = read_script("docs/deployment.md").split("#### الاستعادة اليدوية", 1)[1].split("### 3.9", 1)[0]
        staying, rollback = guide.split("**التراجع إلى إصدار أقدم من 0.27.0.**", 1)
        self.assertEqual(
            re.findall(r"^REVOKE .+$", rollback, re.MULTILINE),
            ['REVOKE UPDATE, DELETE, TRUNCATE, TRIGGER ON auditlog_auditevent FROM :"app_user";'],
        )
        # وفي حالة البقاء تُنشأ الجداول قبل تسميتها
        self.assertLess(staying.index("docker compose run --rm migrate"), staying.index("REVOKE "))

    def test_verifier_checks_exactly_what_the_migrations_revoke(self):
        listed = read_script("scripts/verify_db_privileges.sh").split('REVOKED="', 1)[1].split('"', 1)[0].split()
        revoked = {}
        for name in (
            "correspondence.migrations.0003_register_protection",
            "correspondence.migrations.0004_letter_templates",
            "correspondence.migrations.0006_letter_gaps",
            "correspondence.migrations.0007_referrals",
            "reports.migrations.0009_official_reference_trigger",
            "reports.migrations.0013_report_preparers_protection",
            "reports.migrations.0015_report_corrections",
        ):
            revoked |= importlib.import_module(f"apps.{name}").REVOKED
        self.assertEqual(listed, [f"{table}:{','.join(privileges)}" for table, privileges in revoked.items()])
        for table in revoked:
            with self.subTest(table=table):
                result = self.verify(granted_table=table)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(table, result.stderr)
