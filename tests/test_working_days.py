from datetime import date

from django.test import TestCase
from django.utils import timezone

from apps.settings_i18n.models import OfficialHoliday
from apps.settings_i18n.services import add_working_days, is_working_day, working_deadline


class WorkingDaysCalculatorTests(TestCase):
    def test_sunday_zero_weekday_mapping(self):
        self.assertTrue(is_working_day(date(2026, 1, 4)))  # الأحد
        self.assertTrue(is_working_day(date(2026, 1, 8)))  # الخميس
        self.assertFalse(is_working_day(date(2026, 1, 9)))  # الجمعة
        self.assertFalse(is_working_day(date(2026, 1, 10)))  # السبت

    def test_skips_weekend_across_friday_saturday(self):
        self.assertEqual(add_working_days(date(2026, 1, 7), 1), date(2026, 1, 8))  # خميس → خميس
        self.assertEqual(add_working_days(date(2026, 1, 8), 1), date(2026, 1, 11))  # خميس → أحد
        self.assertEqual(add_working_days(date(2026, 1, 8), 3), date(2026, 1, 13))  # خميس → ثلاثاء

    def test_skips_official_holiday(self):
        OfficialHoliday.objects.create(date=date(2026, 1, 11), name_ar="عطلة رسمية")
        self.assertEqual(add_working_days(date(2026, 1, 8), 1), date(2026, 1, 12))
        self.assertEqual(add_working_days(date(2026, 1, 8), 3), date(2026, 1, 14))

    def test_consecutive_holidays_skipped(self):
        OfficialHoliday.objects.create(date=date(2026, 1, 11), name_ar="عطلة أولى")
        OfficialHoliday.objects.create(date=date(2026, 1, 12), name_ar="عطلة ثانية")
        self.assertEqual(add_working_days(date(2026, 1, 8), 1), date(2026, 1, 13))

    def test_holiday_on_weekend_is_ignored(self):
        OfficialHoliday.objects.create(date=date(2026, 1, 9), name_ar="عطلة تصادف الجمعة")
        self.assertEqual(add_working_days(date(2026, 1, 8), 1), date(2026, 1, 11))

    def test_working_deadline_keeps_time_of_day(self):
        now = timezone.now()
        deadline = working_deadline(now, 3)
        self.assertEqual(timezone.localdate(deadline), add_working_days(timezone.localdate(), 3))
        self.assertIsNotNone(deadline.tzinfo)

    def test_working_deadline_uses_local_date_not_utc(self):
        from datetime import datetime, timezone as utc_timezone

        now = datetime(2026, 1, 3, 21, 30, tzinfo=utc_timezone.utc)
        deadline = working_deadline(now, 3)
        self.assertEqual(timezone.localdate(deadline), date(2026, 1, 7))
