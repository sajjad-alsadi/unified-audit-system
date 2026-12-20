"""إصلاحات المراجعة (الجولة الباقية) — محور dataops.

م-29: السجلات الملغاة منطقياً تدخل دفعة الإتلاف، وتُفحص روابط PROTECT قبل الاعتماد (PRD D11).
"""

from datetime import timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.findings.models import Finding
from apps.responses.models import ResponseAttachment
from apps.retention import destruction
from apps.retention.models import DestructionRequest
from apps.workpapers.models import EvidenceFile

from tests.test_retention_destruction import DestructionSetup


class SoftDeletedItemsTests(DestructionSetup):
    """م-29: الملغى منطقياً يدخل الدفعة فلا يمنع إتلاف آبائه، وتُفحص روابط PROTECT قبل الاعتماد."""

    def test_soft_deleted_child_is_snapshotted_and_destroyed(self):
        engagement = self.make_engagement()
        data = self.populate(engagement)
        self.complete(engagement, timezone.now() - timedelta(days=365 * 10 + 60))
        ResponseAttachment.objects.filter(pk=data["attachment"].pk).update(is_deleted=True)
        request = destruction.create_batch_request(engagement, self.auditor)
        self.assertTrue(request.items.filter(kind="response_attachment").exists())
        destruction.approve_request(request, self.head)
        destruction.execute_request(request, self.supervisor)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.EXECUTED)
        self.assertFalse(ResponseAttachment.objects.filter(pk=data["attachment"].pk).exists())
        self.assertFalse(Finding.objects.filter(pk=data["finding"].pk).exists())

    def test_item_soft_deleted_after_request_is_still_destroyed(self):
        request = self.make_request()
        EvidenceFile.objects.update(is_deleted=True)
        destruction.approve_request(request, self.head)
        destruction.execute_request(request, self.supervisor)
        self.assertEqual(EvidenceFile.objects.count(), 0)

    def test_approval_refused_when_an_outside_record_protects_an_item(self):
        request = self.make_request()
        with mock.patch.object(destruction, "_delete_item_rows", side_effect=_protected_error):
            with self.assertRaises(ValidationError):
                destruction.approve_request(request, self.head)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.REQUESTED)

    def test_approval_dry_run_leaves_items_in_place(self):
        request = self.make_request()
        destruction.approve_request(request, self.head)
        self.assertEqual(Finding.objects.count(), 1)
        self.assertEqual(EvidenceFile.objects.count(), 1)


def _protected_error(*args, **kwargs):
    from django.db.models import ProtectedError

    raise ProtectedError("protected", set())
