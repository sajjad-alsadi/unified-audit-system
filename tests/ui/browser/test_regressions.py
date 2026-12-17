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
