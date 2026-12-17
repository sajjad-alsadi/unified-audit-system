"""حاجز G3: سجل المسارات (tasks/plan-ui-reimagine.md §1.3).

يعدّد كل مسار في التطبيق ويفشل إن وُجد مسار غير مصنَّف، فلا يتسرب مسار صفحة أو تنزيل جديد
بلا قرار صريح بشأنه (وبالتالي بلا إدراج في مصفوفة تغطية الواجهة). مسارات POST فقط تُصنَّف تلقائياً
بكشف المزيّن `require_POST`، فلا تحتاج إدخالاً يدوياً.
"""
from django.test import SimpleTestCase

from tests.ui.route_kinds import ROUTE_KINDS
from tests.ui.routes import VALID_KINDS, Route, audit_registry, collect_routes


def _r(key, post_only=False):
    return Route(key=key, pattern="/" + key.replace(":", "/") + "/", post_only=post_only)


class RegistryLogicTests(SimpleTestCase):
    """الدالة النقية: كل حالة فشل تُثبَت بمدخلات اصطناعية (أحمر قبل الأخضر)."""

    def test_unclassified_get_route_is_reported(self):
        result = audit_registry([_r("app:new_page")], {})
        self.assertEqual(result.unclassified, ["app:new_page"])

    def test_post_only_route_needs_no_entry(self):
        result = audit_registry([_r("app:do_it", post_only=True)], {})
        self.assertEqual(result.unclassified, [])

    def test_stale_entry_is_reported(self):
        result = audit_registry([], {"app:gone": "page"})
        self.assertEqual(result.stale, ["app:gone"])

    def test_invalid_kind_is_reported(self):
        result = audit_registry([_r("app:x")], {"app:x": "widget"})
        self.assertEqual(result.invalid_kind, ["app:x=widget"])

    def test_post_only_route_listed_as_page_is_inconsistent(self):
        result = audit_registry([_r("app:x", post_only=True)], {"app:x": "page"})
        self.assertEqual(result.inconsistent, ["app:x"])

    def test_clean_registry_has_no_findings(self):
        result = audit_registry([_r("app:a"), _r("app:b", post_only=True)], {"app:a": "page"})
        self.assertTrue(result.ok)


class RealRegistryTests(SimpleTestCase):
    """السجل الفعلي ضد مسارات المشروع."""

    def setUp(self):
        self.routes = collect_routes()
        self.result = audit_registry(self.routes, ROUTE_KINDS)

    def test_every_route_is_classified(self):
        self.assertEqual(
            self.result.unclassified,
            [],
            "مسارات جديدة غير مصنَّفة؛ أضفها إلى tests/ui/route_kinds.py بنوعها "
            f"({', '.join(sorted(VALID_KINDS))}) بعد أن تقرر كيف تُفحص واجهتها:\n" + "\n".join(self.result.unclassified),
        )

    def test_no_stale_entries(self):
        self.assertEqual(self.result.stale, [], "إدخالات لمسارات لم تعد موجودة:\n" + "\n".join(self.result.stale))

    def test_kinds_are_valid_and_consistent(self):
        self.assertEqual(self.result.invalid_kind, [])
        self.assertEqual(self.result.inconsistent, [], "مسار POST فقط مصنَّف صفحةً أو تنزيلاً:\n" + "\n".join(self.result.inconsistent))

    def test_detection_sees_post_only_routes(self):
        # حارس على الحارس: لو تعطّل كشف المزيّن لصارت كل المسارات تحتاج تصنيفاً يدوياً بلا تنبيه
        self.assertGreater(sum(1 for r in self.routes if r.post_only), 50)

    def test_registry_is_not_trivially_small(self):
        self.assertGreater(len(self.routes), 150)
