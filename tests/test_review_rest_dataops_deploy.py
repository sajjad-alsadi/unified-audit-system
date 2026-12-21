"""إصلاحات المراجعة (الجولة الباقية) — محور dataops: ملفات النشر.

ن-48: مهلة gunicorn صريحة تكفي للاستيراد وتوليد PDF، ومهلة قراءة nginx لا تقل عنها، وعدد العمال قابل للضبط.
ن-49: nginx يخفي إصداره، ويقيّد معدل طلبات مسار الدخول، ولا يكرر ترويستي X-Frame-Options وHSTS اللتين
يضبطهما Django (التكرار كان يعطّل معاينة الأدلة SAMEORIGIN ويرسل HSTS بقيمتين) (PRD 11، A7).
"""

import os
import re

from django.test import SimpleTestCase

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    with open(os.path.join(REPO_ROOT, *parts), encoding="utf-8") as handle:
        return handle.read()


def _seconds(value):
    match = re.fullmatch(r"(\d+)(s|m)?", value)
    number = int(match.group(1))
    return number * 60 if match.group(2) == "m" else number


class GunicornTimeoutTests(SimpleTestCase):
    def setUp(self):
        self.dockerfile = _read("Dockerfile")

    def _cmd_timeout(self):
        match = re.search(r'"--timeout",\s*"(\d+)"', self.dockerfile)
        self.assertIsNotNone(match, "يجب ضبط --timeout صراحة في أمر gunicorn")
        return int(match.group(1))

    def test_gunicorn_timeout_is_explicit_and_long_enough(self):
        self.assertGreaterEqual(self._cmd_timeout(), 120)
        self.assertIn('"--graceful-timeout"', self.dockerfile)

    def test_worker_count_is_tunable(self):
        self.assertNotIn('"--workers", "3"', self.dockerfile)
        self.assertRegex(self.dockerfile, r"WEB_CONCURRENCY=\d+")

    def test_nginx_read_timeout_covers_gunicorn_timeout(self):
        nginx = _read("deploy", "nginx.conf")
        match = re.search(r"proxy_read_timeout\s+(\d+[sm]?);", nginx)
        self.assertIsNotNone(match, "يجب ضبط proxy_read_timeout")
        self.assertGreaterEqual(_seconds(match.group(1)), self._cmd_timeout())


class NginxHardeningTests(SimpleTestCase):
    def setUp(self):
        self.nginx = _read("deploy", "nginx.conf")

    def test_server_tokens_off(self):
        self.assertRegex(self.nginx, r"server_tokens\s+off;")

    def test_login_is_rate_limited(self):
        zone = re.search(r"limit_req_zone\s+\$binary_remote_addr\s+zone=(\w+):", self.nginx)
        self.assertIsNotNone(zone)
        login_block = re.search(r"location\s+~\s+\S*login\S*\s*\{(.*?)\}", self.nginx, re.S)
        self.assertIsNotNone(login_block, "يجب وجود location خاص بمسار الدخول")
        self.assertIn(f"limit_req zone={zone.group(1)}", login_block.group(1))
        self.assertIn("proxy_pass http://web:8000;", login_block.group(1))
        self.assertIn("X-Real-IP", login_block.group(1))

    def test_no_duplicate_frame_or_hsts_headers(self):
        self.assertNotIn("add_header X-Frame-Options", self.nginx)
        self.assertNotIn("add_header Strict-Transport-Security", self.nginx)


class ProductionBuildConfigurationTests(SimpleTestCase):
    def test_collectstatic_generates_secret_and_configures_smtp(self):
        dockerfile = _read("Dockerfile")
        self.assertIn("secrets.token_urlsafe", dockerfile)
        self.assertIn("SMTP_HOST=", dockerfile)
        self.assertNotIn("build-only-key", dockerfile)

    def test_deploy_ci_generates_secret_and_configures_smtp(self):
        workflow = _read(".github", "workflows", "tests.yml")
        self.assertIn("secrets.token_urlsafe", workflow)
        self.assertIn("SMTP_HOST: smtp.ci.invalid", workflow)
        self.assertNotIn("ci-deploy-check-secret", workflow)
