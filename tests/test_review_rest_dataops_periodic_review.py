"""إصلاحات المراجعة (الجولة الباقية) — محور dataops: سجل الأعمال الرقابية الدورية.

م-34: لا يعدّل القيد إلا منشئه أو مدققه أو صاحب صلاحية الاعتماد الإشرافي؛ ولا يُنسب القيد لمستخدم آخر
دون تلك الصلاحية؛ وتحويل «مخالفة» أو فك ربط ملاحظتها يتطلبها؛ ويسجّل الحدث القيم قبل التعديل وبعده
(PRD س3.1، 9.3، D4).
"""

from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.periodic_review.models import PeriodicReview, Result, TransactionType

from tests.base import make_user
from tests.test_periodic_review import PeriodicReviewSetup, _login


class PeriodicReviewEditControlTests(PeriodicReviewSetup):
    def setUp(self):
        super().setUp()
        self.other_auditor = make_user("auditor2", "auditor")

    def test_unrelated_auditor_cannot_edit_entry(self):
        review = self.create_review()
        _login(self.client, self.other_auditor.username)
        url = reverse("periodic_review:edit", args=[review.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        response = self.client.post(url, self.create_payload(auditor=str(self.other_auditor.pk), notes="تعديل"))
        self.assertEqual(response.status_code, 403)
        review.refresh_from_db()
        self.assertEqual(review.notes, "")
        self.assertFalse(AuditEvent.objects.filter(event_code="periodic_review_updated").exists())

    def test_auditor_cannot_attribute_new_entry_to_another_user(self):
        _login(self.client, self.auditor.username)
        self.client.post(reverse("periodic_review:create"), self.create_payload(auditor=str(self.other_auditor.pk)))
        review = PeriodicReview.objects.get()
        self.assertEqual(review.auditor, self.auditor)

    def test_auditor_cannot_reassign_own_entry(self):
        review = self.create_review()
        _login(self.client, self.auditor.username)
        self.client.post(
            reverse("periodic_review:edit", args=[review.pk]),
            self.create_payload(auditor=str(self.other_auditor.pk), notes="تعديل"),
        )
        review.refresh_from_db()
        self.assertEqual(review.auditor, self.auditor)

    def test_auditor_cannot_clear_violation_or_unlink_finding(self):
        review = self.create_review(result=Result.VIOLATION, finding=self.finding)
        _login(self.client, self.auditor.username)
        response = self.client.post(
            reverse("periodic_review:edit", args=[review.pk]),
            self.create_payload(result=Result.ACCEPTED, finding=""),
        )
        self.assertEqual(response.status_code, 200)
        review.refresh_from_db()
        self.assertEqual(review.result, Result.VIOLATION)
        self.assertEqual(review.finding, self.finding)

    def test_supervisor_can_clear_violation_and_event_keeps_before_and_after(self):
        review = self.create_review(result=Result.VIOLATION, finding=self.finding)
        _login(self.client, self.supervisor.username)
        response = self.client.post(
            reverse("periodic_review:edit", args=[review.pk]),
            self.create_payload(result=Result.ACCEPTED, finding="", transaction_type=TransactionType.RECEIPTS),
        )
        self.assertRedirects(response, reverse("periodic_review:list"))
        event = AuditEvent.objects.get(event_code="periodic_review_updated")
        changes = event.detail["changes"]
        self.assertEqual(changes["result"], [Result.VIOLATION, Result.ACCEPTED])
        self.assertEqual(changes["finding"], [str(self.finding.pk), ""])
        self.assertEqual(changes["transaction_type"][1], TransactionType.RECEIPTS)
        self.assertNotIn("entity", changes)

    def test_auditor_list_offers_only_reviewers(self):
        from apps.periodic_review.forms import PeriodicReviewForm

        form = PeriodicReviewForm(user=self.supervisor)
        auditors = set(form.fields["auditor"].queryset)
        self.assertIn(self.auditor, auditors)
        self.assertNotIn(self.auditee, auditors)
        self.assertNotIn(self.sysadmin, auditors)
