import threading
from unittest import skipUnless

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.txn_analysis.models import TxnRule
from apps.txn_analysis.services import approve_rule

from tests.base import make_user


@skipUnless(
    connection.vendor == "postgresql",
    "اختبار تزامن اعتماد القواعد يتطلب PostgreSQL حقيقية",
)
class TxnRuleApprovalRaceTests(TransactionTestCase):
    def test_only_one_concurrent_approval_succeeds(self):
        creator = make_user("rule_race_creator", "auditor")
        approvers = [
            make_user("rule_race_approver_1", "supervisor"),
            make_user("rule_race_approver_2", "supervisor"),
        ]
        rule = TxnRule.objects.get(code="amount_threshold", version_no=1)
        rule.created_by = creator
        rule.save(update_fields=["created_by"])
        rule_id = rule.pk
        approver_ids = [approver.pk for approver in approvers]
        results = {}
        start = threading.Barrier(2)

        def attempt(index):
            try:
                connection.close()
                start.wait(10)
                current = TxnRule.objects.get(pk=rule_id)
                approver = User.objects.get(pk=approver_ids[index])
                approve_rule(current, approver)
                results[index] = "success"
            except ValidationError:
                results[index] = "rejected"
            except Exception as exc:
                results[index] = f"error: {exc}"
            finally:
                connection.close()

        threads = [threading.Thread(target=attempt, args=(index,)) for index in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(45)

        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(sorted(results.values()), ["rejected", "success"], results)
        rule.refresh_from_db()
        self.assertIsNotNone(rule.approved_by_id)
        self.assertTrue(rule.is_enabled)
        self.assertEqual(AuditEvent.objects.filter(event_code="txn_rule_approved").count(), 1)
