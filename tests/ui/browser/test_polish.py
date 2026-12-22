"""صقل المكوّنات (tasks/plan-ui-polish-layer.md): محاذاة النص، وإطار الحقل وزره، وأيقونات الرسائل."""
from django.urls import reverse

from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset

# منتصف حبر تسمية فعلية (من أعلى الألف إلى أسفل الراء) مقابل منتصف العنصر
OFFSET = """(el) => {
  const host = document.createElement('span');
  el.replaceChildren(host);
  host.textContent = 'اعتماد التقرير';
  const probe = document.createElement('span');
  probe.style.cssText = 'display:inline-block;width:0;height:0';
  host.append(probe);
  const cs = getComputedStyle(host), ctx = document.createElement('canvas').getContext('2d');
  ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  const ink = ctx.measureText('اعتماد التقرير');
  const baseline = probe.getBoundingClientRect().bottom, box = el.getBoundingClientRect();
  return baseline - (ink.actualBoundingBoxAscent - ink.actualBoundingBoxDescent) / 2 - (box.top + box.height / 2);
}"""


class PolishTests(BrowserTestCase):
    def open(self, path, locale="ar", width=1280):
        page = self.new_context(width=width, height=900, locale=locale, dark=False).new_page()
        page.goto(self.live_server_url + path, wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        return page

    def add(self, page, html):
        page.evaluate("(h) => document.querySelector('.uas-auth__box').insertAdjacentHTML('beforeend', h)", html)

    def test_text_sits_in_the_middle_of_buttons_and_badges(self):
        page = self.open("/login/")
        self.add(page, '<button class="btn" data-variant="outline" id="a">س</button>'
                       '<button class="btn" data-variant="outline" data-size="sm" id="b">س</button>'
                       '<span class="badge" id="c">س</span><span class="uas-risk uas-risk--high" id="d">س</span>')
        for name in "abcd":
            with self.subTest(element=name):
                offset = page.eval_on_selector(f"#{name}", OFFSET)
                self.assertLessEqual(abs(offset), 1, f"النص منزاح {offset:.2f}px عن المنتصف")

    def test_password_field_and_its_button_share_one_frame(self):
        for locale, path, inner in (("ar", "/login/", "Left"), ("en", "/en/login/", "Right")):
            with self.subTest(locale=locale):
                page = self.open(path, locale)
                field = page.evaluate(f"getComputedStyle(document.querySelector('input[name=password]')).border{inner}Width")
                self.assertEqual(field, "0px", "حدّ فاصل بين الحقل وزره")
                gap = page.evaluate(
                    "() => { const a = document.querySelector('.uas-pw input').getBoundingClientRect(),"
                    " b = document.querySelector('.uas-pw-toggle').getBoundingClientRect();"
                    " return Math.max(a.left, b.left) - Math.min(a.right, b.right); }"
                )
                self.assertAlmostEqual(gap, 0, delta=0.5)

    def test_every_message_tone_has_its_own_icon(self):
        page = self.open("/login/")
        tones = ("info", "success", "warning", "error")
        self.add(page, "".join(f'<div class="alert alert-{tone}" id="{tone}">نص</div>' for tone in tones))
        icons = [page.evaluate(f"getComputedStyle(document.getElementById('{tone}'), '::before').maskImage") for tone in tones]
        self.assertNotIn("none", icons)
        self.assertEqual(len(set(icons)), 4, "الدرجة تُميَّز بالأيقونة لا باللون وحده")

    def test_toast_stays_on_screen_and_out_of_the_page_flow(self):
        page = self.open("/login/")
        before = page.evaluate("document.documentElement.scrollHeight")
        self.add(page, '<div class="uas-toast alert alert-success" id="t">تم الحفظ</div><div class="alert alert-info" id="i">ثابتة</div>')
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('#t')).position"), "fixed")
        page.evaluate("document.querySelector('#i').remove()")
        self.assertEqual(page.evaluate("document.documentElement.scrollHeight"), before, "التنبيه يزيح المحتوى")
        box = page.locator("#t").bounding_box()
        self.assertGreater(box["y"], 700, "التنبيه ليس في أسفل الشاشة")


@FAST_HASHER
class MyTasksColumnTests(BrowserTestCase):
    def test_task_title_stays_readable_beside_the_row_actions(self):
        demo = build_demo_dataset()
        page = self.new_context(width=1280, cookies=[session_cookie(demo.users["aud1"], self.live_server_url)]).new_page()
        page.goto(self.live_server_url + reverse("tasks:my_tasks"), wait_until="networkidle")
        widths = page.eval_on_selector_all("table.uas-cards tbody tr", "rows => rows.map(r => r.querySelector('.col-text').getBoundingClientRect().width)")
        self.assertTrue(widths)
        self.assertGreaterEqual(min(widths), 144)
        self.assertLessEqual(page.eval_on_selector(".uas-tablewrap", "w => w.scrollWidth - w.clientWidth"), 1)
