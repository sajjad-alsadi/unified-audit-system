"""الإعدادات تفشل مغلقة خارج وضع التطوير (م-07): لا SQLite صامتة، ولا مفتاح تشفير معطوب يُستبدل بالأصفار،
ولوحة Django الإدارية في التطوير تمر عبر دخول النظام بالمصادقة الثنائية."""
import os
import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase

from tests.test_settings_security import FIELD_KEY, PROD_SECRET_KEY

BASE_DIR = Path(__file__).resolve().parent.parent


def run_python(code, **env_overrides):
    env = {k: v for k, v in os.environ.items() if k not in ("POSTGRES_HOST", "ALLOW_SQLITE", "FIELD_ENCRYPTION_KEY")}
    env.update({"DEBUG": "0", "SECRET_KEY": PROD_SECRET_KEY, "FIELD_ENCRYPTION_KEY": FIELD_KEY, "SMTP_HOST": "smtp.test.invalid", "SMTP_TLS": "1", "DJANGO_SETTINGS_MODULE": "config.settings"})
    env.update(env_overrides)
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=BASE_DIR, env=env)


ENGINE = "import django\ndjango.setup()\nfrom django.conf import settings\nprint(settings.DATABASES['default']['ENGINE'])\n"


class DatabaseFailClosedTests(SimpleTestCase):
    def test_production_without_postgres_gets_no_database(self):
        result = run_python(ENGINE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "django.db.backends.dummy")

    def test_explicit_opt_in_allows_sqlite(self):
        result = run_python(ENGINE, ALLOW_SQLITE="1")
        self.assertEqual(result.stdout.strip(), "django.db.backends.sqlite3", result.stderr)

    def test_development_keeps_sqlite(self):
        result = run_python(ENGINE, DEBUG="1", SECRET_KEY="")
        self.assertEqual(result.stdout.strip(), "django.db.backends.sqlite3", result.stderr)

    def test_deploy_check_warns_without_postgres(self):
        env = {k: v for k, v in os.environ.items() if k != "POSTGRES_HOST"}
        env.update({"DEBUG": "0", "SECRET_KEY": PROD_SECRET_KEY, "FIELD_ENCRYPTION_KEY": FIELD_KEY, "SMTP_HOST": "smtp.test.invalid", "SMTP_TLS": "1", "ALLOW_SQLITE": "1"})
        result = subprocess.run([sys.executable, "manage.py", "check", "--deploy"], capture_output=True, text=True, cwd=BASE_DIR, env=env)
        self.assertIn("auditlog.W004", result.stdout + result.stderr)


class EncryptionKeyTests(SimpleTestCase):
    def test_malformed_key_is_rejected_even_in_development(self):
        result = run_python(ENGINE, DEBUG="1", FIELD_ENCRYPTION_KEY="not*base64!!")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FIELD_ENCRYPTION_KEY", result.stderr)

    def test_short_key_is_rejected_in_development(self):
        result = run_python(ENGINE, DEBUG="1", FIELD_ENCRYPTION_KEY="c2hvcnQ=")
        self.assertNotEqual(result.returncode, 0)


ADMIN_LOGIN = (
    "import django\ndjango.setup()\n"
    "from django.test import RequestFactory\n"
    "from django.urls import resolve\n"
    "request = RequestFactory().get('/django-admin/login/')\n"
    "match = resolve('/django-admin/login/')\n"
    "response = match.func(request, *match.args, **match.kwargs)\n"
    "print(response.status_code, response['Location'])\n"
)


class DjangoAdminLoginTests(SimpleTestCase):
    def test_development_admin_login_goes_through_app_login(self):
        result = run_python(ADMIN_LOGIN, DEBUG="1", SECRET_KEY="")
        self.assertEqual(result.returncode, 0, result.stderr)
        status, location = result.stdout.split()
        self.assertEqual(status, "302")
        self.assertTrue(location.startswith("/login/"), location)
