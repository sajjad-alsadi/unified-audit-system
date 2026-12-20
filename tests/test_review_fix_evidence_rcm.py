"""ع-04 وع-01: محتوى مصفوفة المخاطر والضوابط يُعدَّل في المسودة وحدها، وكل إضافة لها منشئ وحدث سجل،
ولا يعتمد النسخة من راجعها أو قدّمها أو كتب صفوفها (PRD 9.3، B7/D4)."""

from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record as real_record
from apps.rcm import services as rcm_services
from apps.rcm.models import RcmControl, RcmRisk, RcmTestProcedure, VersionState

from tests.test_rcm import RcmBaseCase
from tests.test_reports import _login_client

FAILURE = "audit service unavailable"


def _fail_on(target):
    def side_effect(event_code, *args, **kwargs):
        if event_code == target:
            raise RuntimeError(FAILURE)
        return real_record(event_code, *args, **kwargs)

    return side_effect


class RcmContentFreezeTests(RcmBaseCase):
    def test_cannot_add_risk_while_under_review(self):
        rcm_services.add_risk(self.supervisor, self.version, 1, "خطر")
        rcm_services.submit_review(self.version, self.supervisor)
        with self.assertRaises(ValidationError):
            rcm_services.add_risk(self.head, self.version, 2, "خطر بعد التقديم")
        self.assertEqual(RcmRisk.objects.filter(version=self.version).count(), 1)

    def test_cannot_add_control_or_procedure_after_review(self):
        risk = rcm_services.add_risk(self.supervisor, self.version, 1, "خطر")
        control = rcm_services.add_control(self.supervisor, risk, 1, "ضابط")
        rcm_services.submit_review(self.version, self.supervisor)
        rcm_services.record_review(self.version, self.head)
        with self.assertRaises(ValidationError):
            rcm_services.add_control(self.head, risk, 2, "ضابط بعد المراجعة")
        with self.assertRaises(ValidationError):
            rcm_services.add_procedure(self.head, control, 1, "إجراء بعد المراجعة")
        self.assertEqual(RcmControl.objects.filter(risk=risk).count(), 1)
        self.assertFalse(RcmTestProcedure.objects.filter(control=control).exists())

    def test_edit_view_rejects_post_under_review(self):
        rcm_services.add_risk(self.supervisor, self.version, 1, "خطر")
        rcm_services.submit_review(self.version, self.supervisor)
        _login_client(self.client, "rcm_sup")
        self.client.post(
            reverse("rcm:version_edit", args=[self.version.pk]),
            {"kind": "risk", "sequence": "2", "title_ar": "خطر مباشر"},
        )
        self.assertFalse(RcmRisk.objects.filter(version=self.version, sequence=2).exists())


class RcmContentAuthorshipTests(RcmBaseCase):
    def test_additions_record_author_and_audit_event(self):
        risk = rcm_services.add_risk(self.supervisor, self.version, 1, "خطر")
        control = rcm_services.add_control(self.auditor, risk, 1, "ضابط")
        procedure = rcm_services.add_procedure(self.head2, control, 1, "إجراء")
        self.assertEqual(risk.created_by, self.supervisor)
        self.assertEqual(control.created_by, self.auditor)
        self.assertEqual(procedure.created_by, self.head2)
        events = AuditEvent.objects.filter(event_code="rcm_content_added")
        self.assertEqual(
            sorted(events.values_list("object_id", flat=True)),
            sorted(str(obj.pk) for obj in (risk, control, procedure)),
        )
        self.assertEqual(events.get(object_id=str(control.pk)).username_snapshot, "rcm_aud")

    def test_new_draft_rows_are_attributed_to_deriving_user(self):
        self._approve()
        draft = rcm_services.new_draft_from(self.version, self.head)
        self.assertTrue(draft.risks.exists())
        self.assertEqual(set(RcmRisk.objects.filter(version=draft).values_list("created_by", flat=True)), {self.head.pk})


class RcmApprovalSegregationTests(RcmBaseCase):
    def _reviewed_by_head(self):
        rcm_services.add_risk(self.supervisor, self.version, 1, "خطر")
        rcm_services.submit_review(self.version, self.supervisor)
        rcm_services.record_review(self.version, self.head)

    def test_reviewer_cannot_approve(self):
        self._reviewed_by_head()
        with self.assertRaises(PermissionDenied):
            rcm_services.approve_version(self.version, self.head)
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, VersionState.REVIEWED)
        self.assertIsNone(self.version.approved_by_id)

    def test_row_author_cannot_approve(self):
        risk = rcm_services.add_risk(self.supervisor, self.version, 1, "خطر")
        rcm_services.add_control(self.head2, risk, 1, "ضابط أضافه المعتمد")
        rcm_services.submit_review(self.version, self.supervisor)
        rcm_services.record_review(self.version, self.head)
        with self.assertRaises(PermissionDenied):
            rcm_services.approve_version(self.version, self.head2)
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, VersionState.REVIEWED)

    def test_submitter_cannot_approve(self):
        rcm_services.add_risk(self.supervisor, self.version, 1, "خطر")
        rcm_services.submit_review(self.version, self.head2)
        rcm_services.record_review(self.version, self.head)
        with self.assertRaises(PermissionDenied):
            rcm_services.approve_version(self.version, self.head2)

    def test_row_author_cannot_review(self):
        risk = rcm_services.add_risk(self.supervisor, self.version, 1, "خطر")
        rcm_services.add_control(self.head, risk, 1, "ضابط أضافه المراجع")
        rcm_services.submit_review(self.version, self.supervisor)
        with self.assertRaises(PermissionDenied):
            rcm_services.record_review(self.version, self.head)
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, VersionState.UNDER_REVIEW)

    def test_independent_approver_succeeds(self):
        self._reviewed_by_head()
        rcm_services.approve_version(self.version, self.head2)
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, VersionState.APPROVED)
        self.assertEqual(self.version.submitted_by, self.supervisor)

    def test_database_rejects_reviewer_as_approver(self):
        from django.db import IntegrityError, transaction
        from django.utils import timezone

        from apps.rcm.models import RcmTemplateVersion

        self._reviewed_by_head()
        with self.assertRaises(IntegrityError), transaction.atomic():
            RcmTemplateVersion.objects.filter(pk=self.version.pk).update(
                state=VersionState.APPROVED, approved_by=self.head, approved_at=timezone.now()
            )


class RcmAtomicityTests(RcmBaseCase):
    def test_add_risk_rolls_back_when_audit_fails(self):
        with patch("apps.rcm.services.record", side_effect=_fail_on("rcm_content_added")):
            with self.assertRaises(RuntimeError):
                rcm_services.add_risk(self.supervisor, self.version, 1, "خطر")
        self.assertFalse(RcmRisk.objects.filter(version=self.version).exists())

    def test_submit_rolls_back_when_audit_fails(self):
        rcm_services.add_risk(self.supervisor, self.version, 1, "خطر")
        with patch("apps.rcm.services.record", side_effect=_fail_on("rcm_version_submitted")):
            with self.assertRaises(RuntimeError):
                rcm_services.submit_review(self.version, self.supervisor)
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, VersionState.DRAFT)
        self.assertIsNone(self.version.submitted_by_id)

    def test_unlink_rolls_back_when_audit_fails(self):
        self._approve()
        rcm_services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        control = self.engagement.rcm_controls.get()
        link = rcm_services.link_finding(self.auditor, self._make_finding(), control)
        with patch("apps.rcm.services.record", side_effect=_fail_on("rcm_finding_unlinked")):
            with self.assertRaises(RuntimeError):
                rcm_services.unlink_finding(self.auditor, link)
        self.assertTrue(control.finding_links.filter(pk=link.pk).exists())


