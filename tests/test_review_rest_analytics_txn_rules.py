"""م-50: إعدادات قواعد الكشف تُنشأ في خدمة ذرية واحدة تسجّل كل المعاملات، والفارغ يرث من النسخة الأم (PRD M8-04، D-16)."""

from datetime import time
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.txn_analysis.models import TxnRule
from apps.txn_analysis.services import approve_rule, create_rule_version

from tests.test_reports import _login_client
from tests.test_txn_analysis import TxnBaseCase


class RuleVersionServiceTests(TxnBaseCase):
    def _approved(self, code="outside_hours", **fields):
        rule = TxnRule.objects.get(code=code)
        for key, value in fields.items():
            setattr(rule, key, value)
        rule.save()
        approve_rule(rule, self.supervisor)
        return rule

    def test_child_inherits_parent_values_for_empty_params(self):
        parent = self._approved(
            weekend_days="5,6", timezone_name="Asia/Dubai", business_start=time(9, 0), business_end=time(15, 0)
        )
        child = create_rule_version(
            "outside_hours",
            self.auditor,
            parent=parent,
            params={"weekend_days": "", "timezone_name": "", "business_start": "", "business_end": "16:00"},
        )
        self.assertEqual(child.weekend_days, "5,6")
        self.assertEqual(child.timezone_name, "Asia/Dubai")
        self.assertEqual(child.business_start, time(9, 0))
        self.assertEqual(child.business_end, time(16, 0))
        self.assertEqual(child.version_no, 2)

    def test_creation_event_records_all_parameters(self):
        parent = self._approved(code="amount_threshold", amount_threshold=Decimal("100"))
        child = create_rule_version(
            "amount_threshold", self.auditor, parent=parent, params={"amount_threshold": "250.50"}
        )
        event = AuditEvent.objects.get(event_code="txn_rule_version_created", object_id=str(child.pk))
        self.assertEqual(event.detail["parent_version"], 1)
        self.assertEqual(event.detail["parameters"]["amount_threshold"], "250.50")
        self.assertEqual(event.detail["parameters"]["weekend_days"], child.weekend_days)
        self.assertEqual(event.detail["parameters"]["timezone_name"], child.timezone_name)

    def test_first_version_of_new_code_is_audited(self):
        TxnRule.objects.filter(code="sequence_gap").delete()
        rule = create_rule_version("sequence_gap", self.auditor, params={})
        self.assertEqual(rule.version_no, 1)
        self.assertFalse(rule.is_enabled)
        event = AuditEvent.objects.get(event_code="txn_rule_version_created", object_id=str(rule.pk))
        self.assertIsNone(event.detail["parent_version"])

    def test_record_failure_rolls_back_creation(self):
        parent = self._approved(code="amount_threshold", amount_threshold=Decimal("100"))
        with patch("apps.txn_analysis.services.record", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                create_rule_version("amount_threshold", self.auditor, parent=parent, params={"amount_threshold": "5"})
        self.assertEqual(TxnRule.objects.filter(code="amount_threshold").count(), 1)

    def test_invalid_parameters_rejected(self):
        parent = self._approved()
        for params in (
            {"timezone_name": "Not/AZone"},
            {"timezone_name": "../../etc/passwd"},
            {"weekend_days": "4,9"},
            {"weekend_days": "friday"},
            {"business_start": "25:00"},
            {"business_start": "17:00", "business_end": "08:00"},
        ):
            with self.subTest(params=params):
                with self.assertRaises(ValidationError):
                    create_rule_version("outside_hours", self.auditor, parent=parent, params=params)
        amount_parent = self._approved(code="amount_threshold", amount_threshold=Decimal("1"))
        for value in ("nan", "-5", "abc", "1e20"):
            with self.subTest(amount=value):
                with self.assertRaises(ValidationError):
                    create_rule_version(
                        "amount_threshold", self.auditor, parent=amount_parent, params={"amount_threshold": value}
                    )
        self.assertEqual(TxnRule.objects.filter(version_no__gt=1).count(), 0)

    def test_parent_must_match_code(self):
        parent = self._approved(code="amount_threshold", amount_threshold=Decimal("1"))
        with self.assertRaises(ValidationError):
            create_rule_version("outside_hours", self.auditor, parent=parent, params={})

    def test_approval_event_records_parameters(self):
        rule = self._approved(code="amount_threshold", amount_threshold=Decimal("750"))
        event = AuditEvent.objects.get(event_code="txn_rule_approved", object_id=str(rule.pk))
        self.assertEqual(event.detail["parameters"]["amount_threshold"], "750.00")


class RuleCreateViewTests(TxnBaseCase):
    def setUp(self):
        super().setUp()
        parent = TxnRule.objects.get(code="outside_hours")
        parent.weekend_days = "5,6"
        parent.timezone_name = "Asia/Dubai"
        parent.save()
        approve_rule(parent, self.supervisor)
        self.parent = parent
        _login_client(self.client, "txn_aud")

    def test_view_child_inherits_and_is_audited_atomically(self):
        response = self.client.post(
            reverse("txn_analysis:rule_create"),
            {"code": "outside_hours", "parent_id": str(self.parent.pk), "weekend_days": "", "timezone_name": "", "business_end": "16:00"},
        )
        self.assertEqual(response.status_code, 302)
        child = TxnRule.objects.get(code="outside_hours", version_no=2)
        self.assertEqual(child.weekend_days, "5,6")
        self.assertEqual(child.timezone_name, "Asia/Dubai")
        event = AuditEvent.objects.get(event_code="txn_rule_version_created", object_id=str(child.pk))
        self.assertEqual(event.detail["parameters"]["business_end"], "16:00")

    def test_view_invalid_parent_id_is_message_not_500(self):
        response = self.client.post(
            reverse("txn_analysis:rule_create"), {"code": "outside_hours", "parent_id": "not-a-uuid"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(TxnRule.objects.filter(code="outside_hours").count(), 1)

    def test_view_invalid_timezone_is_message_not_saved(self):
        response = self.client.post(
            reverse("txn_analysis:rule_create"),
            {"code": "outside_hours", "parent_id": str(self.parent.pk), "timezone_name": "Mars/Base"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(TxnRule.objects.filter(code="outside_hours").count(), 1)

    def test_form_does_not_prefill_values_that_override_parent(self):
        response = self.client.get(reverse("txn_analysis:rule_list"))
        content = response.content.decode()
        self.assertNotIn('value="4,5"', content)
        self.assertNotIn('value="Asia/Baghdad"', content)
