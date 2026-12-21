import base64
import os
import secrets
import subprocess
import sys
from pathlib import Path

from django.test import TestCase

BASE_DIR = Path(__file__).resolve().parent.parent
INSECURE_DEFAULT = "insecure-dev-only-secret-key-change-me"
FIELD_KEY = base64.b64encode(b"\x01" * 32).decode()
PROD_SECRET_KEY = secrets.token_urlsafe(48)


def production_env(**env_overrides):
    env = os.environ.copy()
    env.update(
        {
            "DEBUG": "0",
            "SECRET_KEY": PROD_SECRET_KEY,
            "FIELD_ENCRYPTION_KEY": FIELD_KEY,
            "SMTP_HOST": "smtp.test.invalid",
            "SMTP_TLS": "1",
        }
    )
    env.update(env_overrides)
    return env


def run_manage(args, **env_overrides):
    return subprocess.run(
        [sys.executable, str(BASE_DIR / "manage.py"), *args],
        capture_output=True,
        text=True,
        cwd=BASE_DIR,
        env=production_env(**env_overrides),
    )


def resolve_url(path, **env_overrides):
    code = (
        "import django\n"
        "django.setup()\n"
        "from django.urls import resolve, Resolver404\n"
        "try:\n"
        f"    resolve({path!r})\n"
        "    print('reachable')\n"
        "except Resolver404:\n"
        "    print('not-found')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=BASE_DIR,
        env=production_env(**env_overrides),
    )
    return result.returncode, result.stdout.strip(), result.stderr


def read_email_backend(**env_overrides):
    code = (
        "import django\n"
        "django.setup()\n"
        "from django.conf import settings\n"
        "print(settings.EMAIL_BACKEND)\n"
    )
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=BASE_DIR,
        env=production_env(**env_overrides),
    )


class SecretKeyGuardTests(TestCase):
    def test_production_without_secret_key_fails_fast(self):
        result = run_manage(["check"], SECRET_KEY="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SECRET_KEY", result.stderr)

    def test_production_with_insecure_default_fails_fast(self):
        result = run_manage(["check"], SECRET_KEY=INSECURE_DEFAULT)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SECRET_KEY", result.stderr)

    def test_production_rejects_placeholder_short_and_low_diversity_keys(self):
        for value in ("change-me-generate-a-random-value", "test", "short", "a" * 32):
            with self.subTest(value=value):
                result = run_manage(["check"], SECRET_KEY=value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("SECRET_KEY", result.stderr)

    def test_production_with_custom_secret_key_passes(self):
        result = run_manage(["check"])
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_development_without_secret_key_still_works(self):
        result = run_manage(["check"], DEBUG="1", SECRET_KEY="")
        self.assertEqual(result.returncode, 0, result.stderr)


class ProductionEmailTests(TestCase):
    def test_production_without_smtp_fails_fast(self):
        result = run_manage(["check"], SMTP_HOST="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SMTP_HOST", result.stderr)

    def test_production_with_tls_disabled_fails_fast(self):
        result = run_manage(["check"], SMTP_TLS="0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SMTP_TLS", result.stderr)

    def test_production_uses_smtp_not_console(self):
        result = read_email_backend()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "django.core.mail.backends.smtp.EmailBackend")

    def test_development_without_smtp_keeps_console_for_local_use(self):
        result = read_email_backend(DEBUG="1", SECRET_KEY="", SMTP_HOST="")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "django.core.mail.backends.console.EmailBackend")


class DjangoAdminIsolationTests(TestCase):
    def test_production_has_no_django_admin(self):
        code, out, err = resolve_url("/django-admin/", DEBUG="0")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "not-found")

    def test_development_keeps_django_admin(self):
        code, out, err = resolve_url("/django-admin/", DEBUG="1", SECRET_KEY="")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "reachable")
