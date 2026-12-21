"""إعادة المراجع نسخة مصفوفة مقدَّمة إلى المسودة بسبب إلزامي وحدث تدقيق داخل المعاملة (PRD M8-01، D-17، 9.3)."""

from unittest import mock

from django.core.exceptions import PermissionDenied
from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.rcm import services
from apps.rcm.models import VersionState

from tests.test_rcm import RcmBaseCase
from tests.test_reports import _login_client


class ReturnToDraftServiceTests(RcmBaseCase):
    def setUp(self):
        super().setUp()
        self._build_children()
        services.submit_review(self.version, self.supervisor)

    def test_reviewer_returns_submitted_version_with_reason(self):
        services.return_to_draft(self.version, self.head, "الضوابط ناقصة")
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, VersionState.DRAFT)
        event = AuditEvent.objects.get(event_code="rcm_version_returned_to_draft", object_id=str(self.version.pk))
        self.assertEqual(event.detail["reason"], "الضوابط ناقصة")
        self.assertEqual(event.detail["version_no"], 1)
        # بعد الإعادة يُعدَّل المحتوى ويُعاد التقديم
        services.add_risk(self.supervisor, self.version, 2, "خطر إضافي")
        services.submit_review(self.version, self.supervisor)

    def test_reason_is_required(self):
        for reason in ("", "   ", None):
            with self.subTest(reason=reason):
                with self.assertRaises(ValueError):
                    services.return_to_draft(self.version, self.head, reason)
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, VersionState.UNDER_REVIEW)

    def test_only_under_review_can_be_returned(self):
        services.record_review(self.version, self.head)
        with self.assertRaises(ValueError):
            services.return_to_draft(self.version, self.head2, "سبب")

    def test_author_cannot_return_own_version(self):
        with self.assertRaises(PermissionDenied):
            services.return_to_draft(self.version, self.supervisor, "سبب")

    def test_record_failure_rolls_back(self):
        with mock.patch("apps.rcm.services.record", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                services.return_to_draft(self.version, self.head, "سبب")
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, VersionState.UNDER_REVIEW)


class ReturnToDraftViewTests(RcmBaseCase):
    def setUp(self):
        super().setUp()
        self._build_children()
        services.submit_review(self.version, self.supervisor)

    def test_reviewer_sees_and_uses_action(self):
        _login_client(self.client, "rcm_head")
        page = self.client.get(reverse("rcm:version_detail", args=[self.version.pk]))
        self.assertContains(page, reverse("rcm:version_return", args=[self.version.pk]))
        response = self.client.post(reverse("rcm:version_return", args=[self.version.pk]), {"reason": "يحتاج تعديلاً"})
        self.assertEqual(response.status_code, 302)
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, VersionState.DRAFT)

    def test_missing_reason_keeps_state(self):
        _login_client(self.client, "rcm_head")
        response = self.client.post(reverse("rcm:version_return", args=[self.version.pk]), {"reason": ""})
        self.assertEqual(response.status_code, 302)
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, VersionState.UNDER_REVIEW)

    def test_requires_review_permission(self):
        _login_client(self.client, "rcm_aud")
        response = self.client.post(reverse("rcm:version_return", args=[self.version.pk]), {"reason": "سبب"})
        self.assertEqual(response.status_code, 403)
        self.version.refresh_from_db()
        self.assertEqual(self.version.state, VersionState.UNDER_REVIEW)
