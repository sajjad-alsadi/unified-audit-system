"""حاجز G3 (الجزء الثاني): كل مسار صفحة يدخل مصفوفة التغطية أو يُستثنى بسبب مكتوب.

يعمل في الحزمة العادية بلا متصفح، فلا يتسرب مسار صفحة بمعاملات (تفاصيل/تعديل) بلا بيانات فحص.
"""
from django.test import SimpleTestCase

from tests.ui.matrix import AUTH_ENTRY, EXEMPT_PAGES, PARAMS, matrix_plan
from tests.ui.route_kinds import ROUTE_KINDS
from tests.ui.routes import collect_routes


class MatrixCoverageTests(SimpleTestCase):
    def setUp(self):
        self.routes = {r.key: r for r in collect_routes()}

    def _pages(self):
        return {k for k, kind in ROUTE_KINDS.items() if kind == "page"}

    def test_every_parameterised_page_has_provider_or_exemption(self):
        missing = sorted(k for k in self._pages() if "<" in self.routes[k].pattern and k not in PARAMS and k not in EXEMPT_PAGES)
        self.assertEqual(missing, [], "صفحات بمعاملات بلا مزوّد بيانات في tests/ui/matrix.py (PARAMS) ولا استثناء مكتوب (EXEMPT_PAGES):\n" + "\n".join(missing))

    def test_exemptions_carry_a_reason_and_are_real_pages(self):
        for key, reason in EXEMPT_PAGES.items():
            self.assertIn(key, self._pages(), f"استثناء لمسار ليس صفحة: {key}")
            self.assertGreater(len(reason.strip()), 15, f"استثناء {key} بلا سبب مفصَّل")

    def test_no_stale_provider_entries(self):
        stale = sorted(k for k in PARAMS if k not in self._pages())
        self.assertEqual(stale, [], "مزوّدات لمسارات لم تعد صفحات:\n" + "\n".join(stale))

    def test_provider_and_exemption_are_exclusive(self):
        self.assertEqual(sorted(set(PARAMS) & set(EXEMPT_PAGES)), [])

    def test_every_auth_page_is_accounted_for(self):
        auth = {k for k, kind in ROUTE_KINDS.items() if kind == "auth_page"}
        self.assertEqual(sorted(auth - set(AUTH_ENTRY)), [], "صفحات مصادقة بلا طريقة وصول في AUTH_ENTRY")
        self.assertEqual(sorted(set(AUTH_ENTRY) - auth), [])

    def test_plan_mentions_every_parameterless_page(self):
        plan = matrix_plan()
        planned = {item.route_key for item in plan}
        parameterless = {k for k in self._pages() if "<" not in self.routes[k].pattern}
        self.assertEqual(sorted(parameterless - planned), [])
