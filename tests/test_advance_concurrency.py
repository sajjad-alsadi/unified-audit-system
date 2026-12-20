from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless

from django.core.management import call_command
from django.db import connection
from django.test import RequestFactory, TransactionTestCase
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.periodic_review import advances
from apps.periodic_review.models import Advance
from apps.universe.models import AuditableEntity
from tests.base import make_user


@skipUnless(connection.vendor == "postgresql", "يتطلب قفل الصفوف في PostgreSQL")
class AdvanceConcurrencyTests(TransactionTestCase):
    def setUp(self):
        call_command("seed_roles")
        self.entity = AuditableEntity.objects.create(name_ar="Example", entity_type="department")
        self.users = [make_user("lead1", "head"), make_user("lead2", "supervisor")]

    def race(self, view, data, *args):
        ready = Barrier(2)

        def post(user):
            try:
                request = RequestFactory().post("/", data)
                request.user = user
                ready.wait(timeout=10)
                return view(request, *args).status_code
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            return sorted(pool.map(post, self.users))

    def test_entry_and_approval_once(self):
        data = dict(number="001", year=2026, entity=self.entity.pk, beneficiary="Example",
                    purpose="Example", amount="100", currency="IQD", paid_on="2026/02/01")
        self.assertEqual(self.race(advances.create, data), [200, 302])
        a = Advance.objects.get()
        self.assertEqual(AuditEvent.objects.filter(event_code="advance_created").count(), 1)
        a.auditor = a.requested_by = make_user("writer")
        a.reviewed_on = a.settled_on = a.paid_on
        a.result = "accepted"
        a.settlement_number = "002"
        a.requested_at = timezone.now()
        a.save()
        self.assertEqual(self.race(advances.action, {}, a.pk, "approve_closure"), [302, 400])
        self.assertEqual(AuditEvent.objects.filter(event_code="advance_approve_closure").count(), 1)
