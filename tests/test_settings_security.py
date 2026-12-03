import base64
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

from django.test import TestCase

BASE_DIR = Path(__file__).resolve().parent.parent
INSECURE_DEFAULT = "insecure-dev-only-secret-key-change-me"
FIELD_KEY = base64.b64encode(b"\x01" * 32).decode()


def run_manage(args, **env_overrides):
    env = os.environ.copy()
    env.update({"DEBUG": "0", "SECRET_KEY": "prod-strong-secret-key-value-42", "FIELD_ENCRYPTION_KEY": FIELD_KEY})
    env.update(env_overrides)
    return subprocess.run(
        [sys.executable, str(BASE_DIR / "manage.py"), *args],
        capture_output=True,
        text=True,
        cwd=BASE_DIR,
        env=env,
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
    env = os.environ.copy()
    env.update({"DEBUG": "0", "SECRET_KEY": "prod-strong-secret-key-value-42", "FIELD_ENCRYPTION_KEY": FIELD_KEY})
    env.update(env_overrides)
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=BASE_DIR,
        env=env,
    )
    return result.returncode, result.stdout.strip(), result.stderr


class SecretKeyGuardTests(TestCase):
    def test_production_without_secret_key_fails_fast(self):
        result = run_manage(["check"], SECRET_KEY="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SECRET_KEY", result.stderr)

    def test_production_with_insecure_default_fails_fast(self):
        result = run_manage(["check"], SECRET_KEY=INSECURE_DEFAULT)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SECRET_KEY", result.stderr)

    def test_production_with_custom_secret_key_passes(self):
        result = run_manage(["check"])
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_development_without_secret_key_still_works(self):
        result = run_manage(["check"], DEBUG="1", SECRET_KEY="")
        self.assertEqual(result.returncode, 0, result.stderr)


class DjangoAdminIsolationTests(TestCase):
    def test_production_has_no_django_admin(self):
        code, out, err = resolve_url("/django-admin/", DEBUG="0")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "not-found")

    def test_development_keeps_django_admin(self):
        code, out, err = resolve_url("/django-admin/", DEBUG="1", SECRET_KEY="")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "reachable")
