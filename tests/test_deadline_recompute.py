from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.auditlog.models import AuditEvent
from apps.findings.models import Finding, Status
from apps.settings_i18n.models import OfficialHoliday
from apps.settings_i18n.services import (
    add_working_days,
    recompute_open_response_deadlines,
    working_deadline,
)
from tests.base import make_user
from tests.test_periodic_review import _login
from tests.test_responses_models import ResponseLifecycleSetup


class DeadlineRecomputeSetup(ResponseLifecycleSetup):
    def setUp(self):
        super().setUp()
        self.sysadmin = make_user("sysroot2", "sysadmin")

    def open_finding(self, days=5):
        finding = self.create_finding()
        finding.status = Status.SENT_TO_AUDITEE
        finding.sent_to_auditee_at = timezone.now()
        finding.response_deadline = working_deadline(timezone.now(), days)
        finding.save()
        return finding

    def holiday_inside_window(self):
        holiday_date = add_working_days(timezone.localdate(), 2)
        return OfficialHoliday.objects.create(date=holiday_date, name_ar="holiday")


class DeadlineRecomputeServiceTests(DeadlineRecomputeSetup):
    def test_added_holiday_inside_window_extends_deadline(self):
        finding = self.open_finding(days=5)
        holiday = self.holiday_inside_window()
        original = finding.response_deadline
        changed = recompute_open_response_deadlines(affected_date=holiday.date, added=True)
        self.assertEqual(len(changed), 1)
        finding.refresh_from_db()
        expected = working_deadline(timezone.now(), 5)
        self.assertEqual(timezone.localdate(finding.response_deadline), timezone.localdate(expected))
        self.assertGreater(finding.response_deadline, original)

    def test_holiday_outside_window_leaves_deadline_unchanged(self):
        finding = self.open_finding(days=5)
        far_holiday = add_working_days(timezone.localdate(), 30)
        changed = recompute_open_response_deadlines(affected_date=far_holiday, added=True)
        self.assertEqual(changed, [])
        finding.refresh_from_db()
        self.assertEqual(timezone.localdate(finding.response_deadline), timezone.localdate(working_deadline(timezone.now(), 5)))

    def test_past_deadline_is_never_touched(self):
        finding = self.open_finding(days=5)
        finding.response_deadline = timezone.now() - timedelta(days=1)
        finding.save()
        holiday = self.holiday_inside_window()
        changed = recompute_open_response_deadlines(affected_date=holiday.date, added=True)
        self.assertEqual(changed, [])
        finding.refresh_from_db()
        self.assertIsNotNone(finding.response_deadline)

    def test_deleted_holiday_never_tightens_deadline(self):
        holiday = self.holiday_inside_window()
        finding = self.open_finding(days=5)
        original = finding.response_deadline
        holiday.delete()
        changed = recompute_open_response_deadlines(affected_date=holiday.date, added=False)
        self.assertEqual(changed, [])
        finding.refresh_from_db()
        self.assertEqual(finding.response_deadline, original)

    def test_closed_finding_is_untouched(self):
        finding = self.open_finding(days=5)
        Finding.objects.filter(pk=finding.pk).update(status=Status.CLOSED)
        original = finding.response_deadline
        holiday = self.holiday_inside_window()
        changed = recompute_open_response_deadlines(affected_date=holiday.date, added=True)
        self.assertEqual(changed, [])
        finding.refresh_from_db()
        self.assertEqual(finding.response_deadline, original)


class DeadlineRecomputeViewTests(DeadlineRecomputeSetup):
    def test_holiday_create_view_extends_and_logs(self):
        finding = self.open_finding(days=5)
        original_iso = finding.response_deadline
        holiday_date = add_working_days(timezone.localdate(), 2)
        _login(self.client, "sysroot2")
        response = self.client.post(
            reverse("app_settings:holiday_create"),
            {"date": holiday_date.isoformat(), "name_ar": "holiday", "year": str(holiday_date.year)},
        )
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        expected = working_deadline(timezone.now(), 5)
        self.assertEqual(timezone.localdate(finding.response_deadline), timezone.localdate(expected))
        event = AuditEvent.objects.get(event_code="response_deadline_recomputed")
        self.assertEqual(event.detail["trigger"], "holiday_created")
        self.assertEqual(event.detail["holiday_date"], holiday_date.isoformat())
        self.assertEqual(event.detail["finding_number"], finding.finding_number)
        self.assertEqual(parse_datetime(event.detail["old_deadline"]), original_iso)
        self.assertEqual(parse_datetime(event.detail["new_deadline"]), finding.response_deadline)

    def test_holiday_delete_view_logs_no_change(self):
        holiday_date = add_working_days(timezone.localdate(), 2)
        holiday = OfficialHoliday.objects.create(date=holiday_date, name_ar="holiday")
        self.open_finding(days=5)
        _login(self.client, "sysroot2")
        response = self.client.post(reverse("app_settings:holiday_delete", args=[holiday.pk]), {"year": str(holiday_date.year)})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(AuditEvent.objects.filter(event_code="response_deadline_recomputed").exists())
