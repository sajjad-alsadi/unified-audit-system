"""حاجز G4 (مقارنة الخط الأساس): منطق مقارنة نتيجة المصفوفة بخط الأساس يُثبَت بلا متصفح.

استُخرج من tests/ui/browser/test_matrix.py ليعمل في الحزمة العادية. السبب: كانت المقارنة تُتجاوز إن حملت
الخانتان `status` فتمرّ صفحة تنتقل من 400 إلى 500 دون أن يلحظها أحد (ملاحظة مراجعة الـPR على `af3c57a`).
"""
from django.test import SimpleTestCase

from tests.ui.matrix import compare_with_baseline

PAGE = {"role": "head1", "checks": {"overlap": 1}}


def snapshot(entry):
    return {"desktop-ar": {"p#0": entry}}


class CompareWithBaselineTests(SimpleTestCase):
    def compare(self, current, base):
        return compare_with_baseline(snapshot(current), snapshot(base))

    def test_identical_results_report_nothing(self):
        self.assertEqual(self.compare(PAGE, PAGE), ([], []))

    def test_check_count_rise_is_worse(self):
        worse, better = self.compare({"role": "head1", "checks": {"overlap": 3}}, PAGE)
        self.assertEqual(better, [])
        self.assertEqual(len(worse), 1)
        self.assertIn("overlap", worse[0])

    def test_check_count_fall_is_better(self):
        worse, better = self.compare({"role": "head1", "checks": {}}, PAGE)
        self.assertEqual(worse, [])
        self.assertEqual(len(better), 1)

    def test_new_page_is_worse_and_vanished_page_is_better(self):
        worse, better = compare_with_baseline(snapshot(PAGE), {"desktop-ar": {}})
        self.assertEqual((len(worse), better), (1, []))
        worse, better = compare_with_baseline({"desktop-ar": {}}, snapshot(PAGE))
        self.assertEqual((worse, len(better)), ([], 1))

    def test_page_turning_unavailable_is_worse_and_turning_available_is_better(self):
        worse, better = self.compare({"status": 403}, PAGE)
        self.assertEqual((len(worse), better), (1, []))
        worse, better = self.compare(PAGE, {"status": 403})
        self.assertEqual((worse, len(better)), ([], 1))

    def test_same_status_reports_nothing(self):
        self.assertEqual(self.compare({"status": 400}, {"status": 400}), ([], []))

    def test_client_error_turning_into_server_error_is_worse(self):
        worse, better = self.compare({"status": 500}, {"status": 400})
        self.assertEqual(better, [])
        self.assertEqual(len(worse), 1)
        self.assertIn("400", worse[0])
        self.assertIn("500", worse[0])

    def test_server_error_turning_into_client_error_is_better(self):
        worse, better = self.compare({"status": 400}, {"status": 500})
        self.assertEqual(worse, [])
        self.assertEqual(len(better), 1)
        self.assertIn("500", better[0])
        self.assertIn("400", better[0])

    def test_any_status_change_demands_an_explicit_baseline_decision(self):
        # 400 ← 403 ليس خطأ خادم، لكنه تغيّر سلوك (رمز مختلف لنفس الصفحة) فلا يمرّ صامتاً
        worse, better = self.compare({"status": 403}, {"status": 400})
        self.assertEqual((len(worse), better), (1, []))
        worse, better = self.compare({"status": 400}, {"status": 403})
        self.assertEqual((worse, len(better)), ([], 1))


class LandedOnRequestedPageTests(SimpleTestCase):
    """استجابة 200 للوجهة النهائية بعد تحويل لا تعني أن الصفحة المطلوبة فُحصت (ملاحظة مراجعة الـPR على `e33fcab`)."""

    def landed(self, requested, final, prefix=""):
        from tests.ui.matrix import landed_on_requested

        return landed_on_requested(requested, final, prefix)

    def test_same_page_counts(self):
        self.assertTrue(self.landed("/planning/plans/1/edit/", "http://testserver/planning/plans/1/edit/"))

    def test_redirect_to_another_page_does_not_count(self):
        self.assertFalse(self.landed("/planning/plans/1/edit/", "http://testserver/planning/plans/1/"))

    def test_locale_prefix_is_part_of_the_requested_page(self):
        self.assertTrue(self.landed("/planning/plans/1/edit/", "http://testserver/en/planning/plans/1/edit/", "/en"))
        self.assertFalse(self.landed("/planning/plans/1/edit/", "http://testserver/planning/plans/1/edit/", "/en"))

    def test_query_string_and_fragment_are_ignored(self):
        self.assertTrue(self.landed("/auditlog/", "http://testserver/auditlog/?page=2#x"))
