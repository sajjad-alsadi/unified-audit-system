"""روابط الملاحظات بضوابط RCM داخل دفعة الإتلاف.

`rcm.FindingControlLink.finding` مفتاح PROTECT، فإن لم يدخل الرابط دفعة المهمة رفض فحص قابلية
الحذف قبل الاعتماد (م-29) إتلاف ملاحظة مربوطة بضابط بعد انتهاء مدة احتفاظها.
"""

from datetime import timedelta

from django.utils import timezone

from apps.rcm.models import (
    EngagementControl,
    EngagementRisk,
    FindingControlLink,
    RcmControl,
    RcmRisk,
    RcmTemplate,
    RcmTemplateVersion,
)
from apps.retention import destruction
from apps.retention.models import DestructionRecord, DestructionRequest

from tests.test_retention_destruction import TEN_YEARS, DestructionSetup


class FindingControlLinkDestructionTests(DestructionSetup):
    def _link_finding_to_control(self, engagement, finding):
        template = RcmTemplate.objects.create(
            title_ar="قالب حوكمة تقنية المعلومات", audit_type="technical", created_by=self.head
        )
        version = RcmTemplateVersion.objects.create(template=template, created_by=self.head)
        risk = RcmRisk.objects.create(
            version=version, sequence=1, title_ar="صلاحيات غير محدّثة", created_by=self.head
        )
        control = RcmControl.objects.create(
            risk=risk, sequence=1, title_ar="مراجعة الصلاحيات سنوياً", created_by=self.head
        )
        engagement_risk = EngagementRisk.objects.create(
            engagement=engagement, source_risk=risk, sequence=1, title_ar=risk.title_ar
        )
        engagement_control = EngagementControl.objects.create(
            engagement=engagement,
            risk=engagement_risk,
            source_control=control,
            sequence=1,
            title_ar=control.title_ar,
        )
        return FindingControlLink.objects.create(
            finding=finding, control=engagement_control, created_by=self.auditor
        )

    def _old_engagement_with_linked_finding(self):
        engagement = self.make_engagement()
        data = self.populate(engagement)
        link = self._link_finding_to_control(engagement, data["finding"])
        self.complete(engagement, timezone.now() - TEN_YEARS - timedelta(days=30))
        return engagement, data, link

    def test_batch_snapshots_finding_control_links(self):
        engagement, _data, link = self._old_engagement_with_linked_finding()
        request = destruction.create_batch_request(engagement, self.auditor)
        self.assertTrue(
            request.items.filter(kind="finding_control_link", object_id=str(link.pk)).exists()
        )

    def test_linked_finding_can_be_approved_and_destroyed(self):
        engagement, data, link = self._old_engagement_with_linked_finding()
        request = destruction.create_batch_request(engagement, self.auditor)
        destruction.approve_request(request, self.head)
        destruction.execute_request(request, self.supervisor)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.EXECUTED)
        self.assertFalse(FindingControlLink.objects.filter(pk=link.pk).exists())
        self.assertFalse(type(data["finding"]).objects.filter(pk=data["finding"].pk).exists())
        self.assertTrue(
            DestructionRecord.objects.filter(request=request, kind="finding_control_link").exists()
        )
        # الضابط المنسوخ جزء من المهمة التي تبقى، ولا يُتلف مع الرابط
        self.assertTrue(EngagementControl.objects.filter(pk=link.control_id).exists())
