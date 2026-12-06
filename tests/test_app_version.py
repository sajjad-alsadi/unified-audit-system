from django.conf import settings
from django.test import TestCase

from apps.core.context_processors import app_version

SEMVER_PATTERN = r"^\d+\.\d+\.\d+$"


class AppVersionTests(TestCase):
    def test_app_version_follows_semver(self):
        self.assertRegex(settings.APP_VERSION, SEMVER_PATTERN)

    def test_context_processor_exposes_app_version(self):
        self.assertEqual(app_version(None)["app_version"], settings.APP_VERSION)

    def test_footer_renders_version_in_both_languages(self):
        ar = self.client.get("/login/")
        self.assertContains(ar, f"v{settings.APP_VERSION}")
        en = self.client.get("/en/login/")
        self.assertContains(en, f"v{settings.APP_VERSION}")
