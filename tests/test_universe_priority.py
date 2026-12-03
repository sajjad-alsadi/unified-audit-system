from django.test import TestCase

from apps.universe.priority import resolve_priority


class ResolvePriorityMatrixTests(TestCase):
    def test_defined_combinations_match_plan_2026_exactly(self):
        cases = [
            ("high", "high", "high", "low", "critical", "annual_mandatory"),
            ("high", "medium", "medium", "low", "high", "annual"),
            ("medium", "medium", "medium", "medium", "medium", "every_18_months"),
            ("low", "low", "low", "high", "low", "as_needed"),
        ]
        for impact, likelihood, level, appetite, priority, frequency in cases:
            with self.subTest(impact=impact, likelihood=likelihood):
                result = resolve_priority(impact, likelihood)
                self.assertTrue(result.defined)
                self.assertEqual(result.level, level)
                self.assertEqual(result.appetite, appetite)
                self.assertEqual(result.priority, priority)
                self.assertEqual(result.frequency, frequency)
                self.assertIsNone(result.proposed_level)

    def test_undefined_combinations_propose_nearest_level_impact_first(self):
        cases = [
            ("high", "low", "high"),
            ("medium", "high", "medium"),
            ("medium", "low", "medium"),
            ("low", "high", "low"),
            ("low", "medium", "low"),
        ]
        for impact, likelihood, proposed_level in cases:
            with self.subTest(impact=impact, likelihood=likelihood):
                result = resolve_priority(impact, likelihood)
                self.assertFalse(result.defined)
                self.assertEqual(result.proposed_level, proposed_level)

    def test_undefined_tie_breaks_toward_conservative_higher_risk(self):
        result = resolve_priority("high", "low")
        self.assertEqual(result.proposed_level, "high")
        self.assertEqual(result.proposed_priority, "critical")
        self.assertEqual(result.proposed_appetite, "low")

    def test_undefined_result_carries_proposed_priority_and_appetite(self):
        result = resolve_priority("low", "high")
        self.assertEqual(result.proposed_level, "low")
        self.assertEqual(result.proposed_priority, "low")
        self.assertEqual(result.proposed_appetite, "high")
        self.assertIsNone(result.level)
        self.assertIsNone(result.priority)

    def test_invalid_inputs_rejected(self):
        for impact, likelihood in [("huge", "high"), ("high", "sometimes"), ("", "")]:
            with self.subTest(impact=impact, likelihood=likelihood):
                with self.assertRaises(ValueError):
                    resolve_priority(impact, likelihood)
