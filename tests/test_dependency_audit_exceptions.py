"""حارس استثناءات فحص الثغرات (CONTRIBUTING.md §8).

كل استثناء في pip-audit مؤقت ومربوط بإصدار الحزمة وبسببه: يفشل الاختبار إن
تغيّر الإصدار (فيُزال الاستثناء) أو إن زال السبب الذي يبرّره.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
WORKFLOW = ROOT / ".github/workflows/tests.yml"

# رقم الثغرة ← الحزمة بإصدارها المتأثر
EXCEPTIONS = {"CVE-2026-137940": "pillow==13.0.0"}


class DependencyAuditExceptionTests(SimpleTestCase):
    def test_only_documented_vulnerabilities_are_ignored(self):
        ignored = re.findall(r"--ignore-vuln[ =](\S+)", WORKFLOW.read_text(encoding="utf-8"))
        self.assertEqual(sorted(ignored), sorted(EXCEPTIONS))
        guide = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        for vulnerability in ignored:
            self.assertIn(vulnerability, guide, "استثناء بلا توثيق في CONTRIBUTING.md §8")

    def test_exception_is_removed_when_the_package_is_upgraded(self):
        pinned = (ROOT / "requirements.in").read_text(encoding="utf-8").splitlines()
        for vulnerability, requirement in EXCEPTIONS.items():
            self.assertIn(requirement, pinned, f"تغيّر إصدار الحزمة: أزل استثناء {vulnerability}")

    def test_vulnerable_imagemath_is_never_used(self):
        """مبرر CVE-2026-137940: الخلل في PIL.ImageMath، والمنصة لا تستعملها."""
        users = [
            str(path.relative_to(ROOT))
            for folder in ("apps", "config", "scripts")
            for path in (ROOT / folder).rglob("*.py")
            if "ImageMath" in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(users, [])
