"""قوائم رأس الصفحة وأزرار الصفوف: اللوحة تبقى داخل الشاشة ولا تُغلق أثناء التعبئة، وأزرار الصف على خط واحد."""
from django.contrib.auth import get_user_model

from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_chart_and_select import RenderCase
from tests.ui.browser.test_matrix import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset
from tests.ui.matrix import matrix_plan


@FAST_HASHER
class ActionMenuTests(RenderCase):
    def test_header_menus_and_row_buttons(self):
        paths = {i.route_key: i.path for i in reversed(matrix_plan(build_demo_dataset()))}
        cookie = session_cookie(get_user_model().objects.get(username="head1"), self.live_server_url)
        for width, height in ((1440, 900), (390, 800)):
            with self.subTest(width=width):
                pg = self.new_context(width=width, height=height, locale="ar", cookies=[cookie]).new_page()
                pg.goto(self.live_server_url + paths["engagements:engagement_detail"], wait_until="networkidle")
                more, cancel = pg.locator(".uas-menu").first, pg.locator(".uas-menu").last
                more.locator("summary").click()
                cancel.locator("summary").click()
                self.assertFalse(more.evaluate("m => m.open"), "فتح قائمة يغلق الأخرى")
                box = cancel.locator(":scope > div").bounding_box()
                self.assertGreaterEqual(box["x"], 0)
                self.assertLessEqual(box["x"] + box["width"], width)
                cancel.locator(":scope > div").click(position={"x": 4, "y": 4})
                self.assertTrue(cancel.evaluate("m => m.open"), "النقر داخل اللوحة لا يغلقها")
                pg.locator("h1").click()
                self.assertFalse(cancel.evaluate("m => m.open"))

                # زر عند بداية السطر: اللوحة تنفتح نحو الداخل ولا تخرج عن مساحة العمل
                pg.evaluate("document.querySelector('.uas-head__actions').prepend(document.querySelector('.uas-menu'))")
                more.locator("summary").click()
                pg.wait_for_timeout(100)
                box, area = more.locator(":scope > div").bounding_box(), pg.locator("main").bounding_box()
                self.assertGreaterEqual(box["x"], area["x"])
                self.assertLessEqual(box["x"] + box["width"], area["x"] + area["width"])

                pg.goto(self.live_server_url + paths["engagements:work_program"], wait_until="networkidle")
                tops = pg.locator(".uas-rowactions").first.locator(".btn:visible").evaluate_all("bs => bs.map(b => b.getBoundingClientRect().top)")
                self.assertEqual(len(tops), 2)
                self.assertAlmostEqual(tops[0], tops[1], delta=0.6)
