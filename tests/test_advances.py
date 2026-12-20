from unittest.mock import patch

from django.urls import reverse

from apps.periodic_review import models
from tests.test_periodic_review import PeriodicReviewSetup, _login


def url(name, *args):
    return reverse("periodic_review:" + name, args=args)


class AdvanceSetup(PeriodicReviewSetup):
    def setUp(self):
        super().setUp()
        _login(self.client, self.auditor.username)
        self.data = dict(number="001", year=2026, entity=self.entity.pk, beneficiary="Private",
                         purpose="Example", amount="100", currency="IQD", paid_on="2026/02/01")

    def create(self, **extra):
        response = self.client.post(url("advance_create"), self.data | extra)
        self.assertEqual(response.status_code, 302)
        self.advance = models.Advance.objects.get(pk=response.url.rstrip("/").split("/")[-1])
        return self.advance

    def act(self, action, expected=302, **data):
        response = self.client.post(url("advance_action", self.advance.pk, action), data)
        self.assertEqual(response.status_code, expected)
        self.advance.refresh_from_db()

    def review(self):
        self.act("review", reviewed_on="2026/02/02", result="accepted")


class AdvanceTests(AdvanceSetup):
    def test_create_review_and_scope(self):
        self.assertEqual(self.client.get(url("advance_create")).status_code, 200)
        a = self.create()
        self.assertEqual(a.number, "001")
        self.assertFalse(a.auditor_id)
        self.assertInAuditLog("advance_created")
        for change in ({}, {"number": "002", "amount": "0"}):
            self.assertEqual(self.client.post(url("advance_create"), self.data | change).status_code, 200)
        self.assertEqual(models.Advance.objects.count(), 1)
        self.create(year=2025)
        other = models.AuditableEntity.objects.create(name_ar="Other", entity_type="department")
        self.create(entity=other.pk)
        self.advance = a
        _login(self.client, self.supervisor.username)
        self.review()
        self.assertEqual(a.auditor, self.supervisor)
        self.assertEqual(a.created_by, self.auditor)
        self.act("review", 400, reviewed_on="2026/02/03", result="accepted")
        for prefix in ("", "/en"):
            self.assertContains(self.client.get(prefix + url("advance", a.pk)), "Private")
        for user in (self.viewer, self.auditee, self.sysadmin):
            _login(self.client, user.username)
            for path in (url("advance", a.pk), url("advance_create"), url("advances")):
                self.assertEqual(self.client.get(path).status_code, 403)
            self.act("review", 403)

    def test_failed_creation_log(self):
        with patch("apps.periodic_review.advances.record", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.create()
        self.assertFalse(models.Advance.objects.exists())
