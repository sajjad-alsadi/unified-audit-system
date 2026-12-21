"""إصلاحات المراجعة (الجولة الباقية) — محور dataops.

ن-36: إعادة التحقق قبل الاعتماد/التنفيذ تفحص الأهلية الزمنية افتراضياً (PRD D11).
"""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.engagements.models import Engagement
from apps.retention import destruction

from tests.test_retention_destruction import DestructionSetup


class ReverifyTimeTests(DestructionSetup):
    """ن-36: إعادة التحقق تفحص الأهلية الزمنية حتى حين لا تمرّر الواجهة now."""

    def test_approve_rechecks_retention_period_by_default(self):
        request = self.make_request()
        # مهمة أُعيد ضبط تاريخ إقفالها إلى قريب بعد الطلب: يجب رفض الاعتماد
        Engagement.objects.filter(pk=request.engagement_id).update(completed_at=timezone.now() - timedelta(days=30))
        request.engagement.refresh_from_db()
        with self.assertRaises(ValidationError):
            destruction.approve_request(request, self.head)
