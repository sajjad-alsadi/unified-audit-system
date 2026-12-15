import os
from unittest import mock

from django.test import TestCase

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    with open(os.path.join(REPO_ROOT, *parts), encoding="utf-8") as handle:
        return handle.read()


class RestoreVerificationWiringTests(TestCase):
    def test_restore_script_runs_chain_check(self):
        script = _read("scripts", "restore_test.sh")
        self.assertIn("check_audit_chain", script)

    def test_restore_script_runs_media_verification(self):
        script = _read("scripts", "restore_test.sh")
        self.assertIn("verify_media_integrity", script)

    def test_restore_script_uses_temp_network(self):
        script = _read("scripts", "restore_test.sh")
        self.assertIn("docker network create", script)
        self.assertIn("docker network rm", script)

    def test_restore_script_supports_image_override(self):
        script = _read("scripts", "restore_test.sh")
        self.assertIn("RESTORE_WEB_IMAGE", script)

    def test_restore_script_records_success_with_chain_and_media(self):
        script = _read("scripts", "restore_test.sh")
        self.assertIn("chain=ok media=ok", script)

    def test_deployment_docs_mention_both_commands(self):
        docs = _read("docs", "deployment.md")
        self.assertIn("check_audit_chain", docs)
        self.assertIn("verify_media_integrity", docs)
