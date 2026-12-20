"""كل حدث تدقيق مسجَّل في الشيفرة له تسمية مقروءة (tasks/plan-audit-event-labels.md §3، الخيار ب).

ما لا تسمية له يظهر في صفحة سجل التدقيق برمزه الخام (`response_attachment_downloaded`). وجد المسح 38 حدثاً مسجَّلاً بلا تسمية؛
هذا الحارس يمسح كل نداء `record("…")` و`event_code="…"` في `apps/` ويفشل مسمّياً الرموز الناقصة، فلا يعود العيب مستقبلاً.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

from apps.auditlog.labels import EVENT_LABELS, event_label

APPS = Path(__file__).resolve().parent.parent / "apps"
# record("…") مباشرة، وaudit_record("…") (اسم مستعار في apps/retention)، والدالتان الوسيطتان `_record(request, "…", finding, …)` في findings/responses
RECORD_CALL = re.compile(r"""\b(?:audit_|_)?record\(\s*(?:request\s*,\s*)?["']([a-z0-9_.]+)["']""")
EVENT_CODE_KW = re.compile(r"""\bevent_code\s*=\s*["']([a-z0-9_.]+)["']""")


def recorded_codes():
    found = {}
    for path in APPS.rglob("*.py"):
        parts = path.relative_to(APPS).parts
        if "migrations" in parts or "tests" in parts or path.name.startswith("test_"):
            continue
        text = path.read_text(encoding="utf-8")
        for pattern in (RECORD_CALL, EVENT_CODE_KW):
            for match in pattern.finditer(text):
                found.setdefault(match.group(1), set()).add(str(path.relative_to(APPS.parent)))
    return found


class EventLabelCoverageTests(SimpleTestCase):
    def test_scan_finds_the_recorded_events(self):
        codes = recorded_codes()
        self.assertGreaterEqual(len(codes), 100, "المسح لا يجد الأحداث؛ تحقق من أنماط record(...)")
        self.assertIn("evidence_downloaded", codes)
        # الدالة الوسيطة _record(request, "code", …) (ملاحظة Codex على PR #143)
        self.assertIn("response_window_opened", codes)
        self.assertIn("finding_created", codes)

    def test_every_recorded_event_has_a_label(self):
        missing = {code: sorted(paths)[0] for code, paths in recorded_codes().items() if code not in EVENT_LABELS}
        self.assertEqual(
            missing,
            {},
            "أحداث تدقيق مسجَّلة بلا تسمية في apps/auditlog/labels.py (تظهر برمزها الخام في السجل):\n"
            + "\n".join(f"  {code}  ← {path}" for code, path in sorted(missing.items())),
        )

    def test_no_label_just_repeats_its_code(self):
        for code in EVENT_LABELS:
            with self.subTest(code=code):
                self.assertNotEqual(str(event_label(code)).strip(), code)
                self.assertTrue(str(event_label(code)).strip())
