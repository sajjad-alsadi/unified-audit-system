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


class ListActionsTests(BrowserTestCase):
    """موضع التصدير وأزرار التصفية واحد في كل قائمة، والتصدير يطابق ما يراه المستخدم (docs/spacing-system.md §8)."""

    LISTS = {
        "universe:entity_list": "head1", "auditlog:list": "head1", "periodic_review:list": "head1",
        "periodic_review:advances": "head1", "tasks:my_tasks": "aud1",
        "planning:plan_list": "head1", "findings:followup_list": "head1", "reports:kpi_dashboard": "head1",
    }

    def open(self, demo, user, path, width=1280):
        page = self.new_context(width=width, cookies=[session_cookie(demo.users[user], self.live_server_url)]).new_page()
        page.goto(self.live_server_url + path, wait_until="networkidle")
        return page

    def test_export_sits_in_the_header_and_filter_buttons_side_by_side(self):
        demo = build_demo_dataset()
        for name, user in self.LISTS.items():
            for width in (1280, 390):
                with self.subTest(page=name, width=width):
                    page = self.open(demo, user, reverse(name), width)
                    self.assertEqual(page.locator("a[data-export]").count(), 1)
                    self.assertEqual(page.locator(".uas-head__actions a[data-export]").count(), 1, "التصدير خارج رأس الصفحة")
                    if not page.locator("form.uas-filters").count():
                        continue
                    apply, reset = page.eval_on_selector_all(
                        "form.uas-filters .btn:not(.uas-date__btn)",
                        "els => els.map(e => { const r = e.getBoundingClientRect(); return {top: r.top, left: r.left, right: r.right}; })",
                    )
                    self.assertAlmostEqual(apply["top"], reset["top"], delta=1)
                    self.assertLessEqual(apply["left"] - reset["right"], 16, "زرا التصفية متباعدان")

    def test_export_link_follows_the_live_filters(self):
        demo = build_demo_dataset()
        for name, user, field, value in (
            ("universe:entity_list", "head1", "type", "department"),
            ("tasks:my_tasks", "aud1", "status", "done"),
            ("auditlog:list", "head1", "result", "failure"),
            ("periodic_review:list", "head1", "result", None),
        ):
            with self.subTest(page=name):
                page = self.open(demo, user, reverse(name))
                select = page.locator(f"form.uas-filters select[name={field}]")
                value = value if value and select.locator(f"option[value='{value}']").count() else select.locator("option").nth(1).get_attribute("value")
                select.select_option(value)
                page.wait_for_url(f"**{field}={value}**")
                page.wait_for_timeout(300)
                self.assertIn(f"{field}={value}", page.get_attribute("a[data-export]", "href"))

    def test_view_switch_keeps_the_live_filters(self):
        demo = build_demo_dataset()
        page = self.open(demo, "aud1", reverse("tasks:my_tasks"))
        page.select_option("form.uas-filters select[name=status]", "done")
        page.wait_for_url("**status=done**")
        for view in ("board", "list"):
            page.wait_for_timeout(300)
            page.click(f"a[data-view={view}]")
            page.wait_for_url(f"**view={view}**")
            self.assertIn("status=done", page.url)
            self.assertEqual(page.input_value("form.uas-filters select[name=status]"), "done")
