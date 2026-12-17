"""انحدارات واجهة مؤكدة بالمتصفح (عيوب أُصلحت في P0-ج): كل اختبار هنا أحمر قبل إصلاحه وأخضر بعده."""
from django.contrib.auth import get_user_model
from django.test import override_settings

from tests.ui.browser.audit import run_audit
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.fixtures import build_demo_dataset
from tests.ui.matrix import matrix_plan

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])


@FAST_HASHER
class MobileRegressionTests(BrowserTestCase):
    def setUp(self):
        self.d = build_demo_dataset()
        self.head = get_user_model().objects.get(username="head1")

    def mobile_page(self):
        return self.new_page(width=390, height=800, cookies=[session_cookie(self.head, self.live_server_url)])

    def audit(self, page, path):
        page.goto(self.live_server_url + path, wait_until="networkidle")
        return run_audit(page, mobile=True, axe=False)

    def test_raw_tables_do_not_overflow_the_page_on_mobile(self):
        # جداول خام بلا غلاف تمرير كانت تدفع الصفحة أفقياً (427px داخل 390px)
        paths = {item.route_key: item.path for item in matrix_plan(self.d)}
        for key in ("txn_analysis:rule_list", "txn_analysis:batch_list", "sampling:run_detail", "sampling:run_list", "txn_analysis:batch_detail"):
            result = self.audit(self.mobile_page(), paths[key])
            self.assertNotIn("page_overflow_x", result.checks, f"{key}: {result.checks.get('page_overflow_x')}")

    def test_bottom_nav_shows_several_links_on_mobile(self):
        # كان كل رابط بعرض 100% (374px) داخل شريط 390px فيظهر رابط واحد فقط من 15
        page = self.mobile_page()
        page.goto(self.live_server_url + "/", wait_until="networkidle")
        stats = page.evaluate("""() => {
          const links = [...document.querySelectorAll('.uas-nav .uas-nav__link')].filter(l => l.offsetParent !== null);
          const vw = innerWidth;
          const rects = links.map(l => l.getBoundingClientRect());
          return { total: links.length, visible: rects.filter(r => r.left >= -1 && r.right <= vw + 1).length,
                   widest: Math.max(...rects.map(r => r.width)), shortest: Math.min(...rects.map(r => r.height)) };
        }""")
        self.assertGreaterEqual(stats["visible"], 4, stats)
        self.assertLess(stats["widest"], 160, stats)
        self.assertGreaterEqual(stats["shortest"], 44, stats)
