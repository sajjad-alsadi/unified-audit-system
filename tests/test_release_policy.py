"""سياسة الإصدار الصارمة (docs/release-policy.md): كل تغيير يرفع APP_VERSION (SemVer) ويُسجَّل في CHANGELOG، ويفرضه CI."""
import sys
import unittest
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import release_policy as rp  # noqa: E402  (سكربت أدوات خارج الحزم)

CHANGELOG = """# سجل التغييرات

## [0.3.0] — 2026-12-20

### أُضيفت
- شيء.

## [0.2.1] — 2026-12-19

- إصلاح.

## [0.2.0] — 2026-12-18

- ميزة.
"""


class SemverTests(SimpleTestCase):
    def test_valid_versions(self):
        for v in ("0.0.1", "0.2.0", "1.0.0", "10.20.30"):
            self.assertEqual(rp.parse_semver(v), tuple(int(x) for x in v.split(".")))

    def test_invalid_versions_are_rejected(self):
        for v in ("1.2", "v1.2.3", "01.2.3", "1.02.3", "1.2.3-beta", "1.2.3.4", "", "a.b.c", "1.2.-3"):
            with self.subTest(v=v), self.assertRaises(ValueError):
                rp.parse_semver(v)

    def test_ordering_is_numeric_not_lexicographic(self):
        self.assertGreater(rp.parse_semver("0.10.0"), rp.parse_semver("0.9.9"))


class ChangelogTests(SimpleTestCase):
    def test_versions_are_listed_newest_first(self):
        self.assertEqual([v for v, _d in rp.changelog_versions(CHANGELOG)], ["0.3.0", "0.2.1", "0.2.0"])

    def test_top_section_must_match_the_app_version(self):
        self.assertEqual(rp.check_changelog("0.3.0", CHANGELOG), [])
        self.assertTrue(rp.check_changelog("0.2.1", CHANGELOG))

    def test_dates_must_be_real_iso_dates(self):
        bad = CHANGELOG.replace("2026-12-20", "2026-13-40")
        self.assertTrue(rp.check_changelog("0.3.0", bad))

    def test_versions_must_strictly_descend(self):
        bad = CHANGELOG.replace("## [0.2.1] — 2026-12-19", "## [0.3.0] — 2026-12-19")
        self.assertTrue(rp.check_changelog("0.3.0", bad))

    def test_top_section_must_have_a_body(self):
        empty = "# x\n\n## [0.3.0] — 2026-12-20\n\n## [0.2.0] — 2026-12-18\n\n- ميزة.\n"
        self.assertTrue(rp.check_changelog("0.3.0", empty))

    def test_legacy_date_headed_sections_are_historical_and_ignored(self):
        legacy = CHANGELOG + "\n## [2026-12-03] — قديم\n\n- x\n"
        self.assertEqual(rp.check_changelog("0.3.0", legacy), [])
        self.assertEqual([v for v, _d in rp.changelog_versions(legacy)], ["0.3.0", "0.2.1", "0.2.0"])

    def test_unreleased_heading_is_not_allowed_anymore(self):
        self.assertTrue(rp.check_changelog("0.3.0", "## [غير منشور]\n\n- x\n\n" + CHANGELOG.split("\n", 2)[2]))


class BumpTests(SimpleTestCase):
    def check(self, base, head, files):
        return rp.check_bump(base, head, files)

    def test_code_change_without_bump_fails(self):
        self.assertTrue(self.check("0.2.0", "0.2.0", ["apps/core/views.py", "CHANGELOG.md"]))

    def test_any_shipping_path_requires_a_bump(self):
        for path in ("templates/base.html", "static/js/app.js", "static/css/app.css", "locale/en/LC_MESSAGES/django.po",
                     "config/settings.py", "requirements.txt", "Dockerfile", "deploy/trivy-ignore-postgres.txt", "apps/x/models.py"):
            with self.subTest(path=path):
                self.assertTrue(self.check("0.2.0", "0.2.0", [path, "CHANGELOG.md"]))

    def test_bump_with_changelog_passes(self):
        self.assertEqual(self.check("0.2.0", "0.2.1", ["apps/core/views.py", "CHANGELOG.md"]), [])

    def test_bump_without_changelog_entry_fails(self):
        self.assertTrue(self.check("0.2.0", "0.2.1", ["apps/core/views.py"]))

    def test_downgrade_fails(self):
        self.assertTrue(self.check("0.2.1", "0.2.0", ["apps/core/views.py", "CHANGELOG.md"]))

    def test_non_shipping_only_changes_do_not_need_a_bump(self):
        for files in (["docs/design-system.md"], ["tasks/plan-x.md"], ["tests/test_x.py"], ["README.md"], [".github/workflows/tests.yml"],
                      ["docs/a.md", "tests/b.py", "tasks/c.md"]):
            with self.subTest(files=files):
                self.assertEqual(self.check("0.2.0", "0.2.0", files), [])

    def test_a_new_migration_requires_at_least_a_minor_bump(self):
        files = ["apps/findings/migrations/0009_x.py", "CHANGELOG.md"]
        self.assertTrue(self.check("0.2.0", "0.2.1", files), "تغيير المخطط يستلزم MINOR على الأقل")
        self.assertEqual(self.check("0.2.0", "0.3.0", files), [])
        self.assertEqual(self.check("0.2.0", "1.0.0", files), [])

    def test_version_read_from_settings_source(self):
        self.assertEqual(rp.read_version('X = 1\nAPP_VERSION = "0.4.2"\n'), "0.4.2")
        with self.assertRaises(ValueError):
            rp.read_version("X = 1")


class RepositoryStateTests(SimpleTestCase):
    def test_the_repository_passes_its_own_policy(self):
        self.assertEqual(rp.check_repo(ROOT), [])

    def test_ci_runs_the_bump_check_on_pull_requests(self):
        workflow = (ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8")
        self.assertIn("scripts/release_policy.py bump-check", workflow)
        self.assertIn("fetch-depth: 0", workflow)

    def test_policy_document_and_contributor_rules_exist(self):
        doc = (ROOT / "docs/release-policy.md").read_text(encoding="utf-8")
        for needle in ("MAJOR", "MINOR", "PATCH", "CHANGELOG", "APP_VERSION"):
            self.assertIn(needle, doc)
        self.assertIn("release-policy.md", (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8"))
        self.assertIn("release-policy.md", (ROOT / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("APP_VERSION", (ROOT / ".github/PULL_REQUEST_TEMPLATE.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
