"""إصلاحات المراجعة (الجولة الباقية) — محور dataops.

م-28: مدة الاحتفاظ بسنوات تقويمية وقيد قاعدة ≥ 10 سنوات (PRD س8.1/D11).
"""

from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.retention import destruction
from apps.retention.models import RetentionCategory
from apps.retention.service import add_years, build_candidates

from tests.test_retention_destruction import DestructionSetup


class CalendarYearsTests(DestructionSetup):
    """م-28: عشر سنوات تقويمية لا 3650 يوماً، وقاعدة لا تقبل أقل من 10 سنوات."""

    def test_add_years_is_calendar_based_and_conservative_on_leap_day(self):
        start = datetime(2016, 3, 1, tzinfo=dt_timezone.utc)
        self.assertEqual(add_years(start, 10), datetime(2026, 3, 1, tzinfo=dt_timezone.utc))
        leap = datetime(2016, 2, 29, tzinfo=dt_timezone.utc)
        self.assertEqual(add_years(leap, 10), datetime(2026, 3, 1, tzinfo=dt_timezone.utc))

    def test_item_is_not_eligible_before_ten_calendar_years(self):
        engagement = self.make_engagement()
        self.populate(engagement)
        # 3650 يوماً + يوم واحد: أقل من عشر سنوات تقويمية (فيها يومان أو ثلاثة كبيسة)
        self.complete(engagement, timezone.now() - timedelta(days=365 * 10 + 1))
        with self.assertRaises(ValidationError):
            destruction.create_batch_request(engagement, self.auditor)
        numbers = {row["engagement_number"] for row in build_candidates()["candidates"]}
        self.assertNotIn(engagement.engagement_number, numbers)

    def test_category_cannot_be_shorter_than_ten_years(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            RetentionCategory.objects.filter(code="findings_responses").update(retention_years=5)

    def test_permanent_category_still_allowed(self):
        RetentionCategory.objects.filter(code="audit_log").update(retention_years=None)
        RetentionCategory.objects.filter(code="findings_responses").update(retention_years=15)
