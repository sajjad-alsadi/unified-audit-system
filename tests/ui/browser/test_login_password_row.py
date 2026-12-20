"""صفّ كلمة المرور في «تسجيل الدخول» يملأ عرض الحقل (tasks/plan-remaining-work.md S1).

الخلل تخطيطي: غلاف `.uas-icwrap` (الأيقونة + الحقل) ابن مباشر لـ`.uas-pw` ولا تشمله قاعدة التمدد، فيبقى بعرضه الطبيعي
ويترك فراغاً بين الحقل والزر، فيبدو صفّ كلمة المرور أقصر من صفّ اسم المستخدم. القياس بالمتصفح لأن العرض الفعلي هو الدليل.
"""
from tests.ui.browser.harness import BrowserTestCase

USERNAME = "input[name=username]"
PASSWORD = "input[name=password]"
TOLERANCE = 0.5


class LoginPasswordRowTests(BrowserTestCase):
    def open(self, path, locale, width):
        page = self.new_context(width=width, height=900, locale=locale, dark=False).new_page()
        page.goto(self.live_server_url + path, wait_until="networkidle")
        return page

    def box(self, page, selector):
        return page.evaluate(
            "(s) => { const r = document.querySelector(s).getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; }",
            selector,
        )

    def test_password_row_fills_the_same_width_as_the_username_field(self):
        for locale, path in (("ar", "/login/"), ("en", "/en/login/")):
            for width in (360, 1400):
                with self.subTest(locale=locale, width=width):
                    page = self.open(path, locale, width)
                    user = self.box(page, ".uas-icwrap:has(" + USERNAME + ")")
                    row = self.box(page, ".uas-pw")
                    wrap = self.box(page, ".uas-pw > .uas-icwrap")
                    toggle = self.box(page, ".uas-pw > [data-pw-toggle]")
                    self.assertAlmostEqual(row["w"], user["w"], delta=TOLERANCE, msg="صفّ كلمة المرور بعرض صفّ اسم المستخدم")
                    # غلاف الحقل يملأ الصفّ كله ما عدا الزر والفجوة؛ لا فراغ بينهما
                    gap = (toggle["x"] - (wrap["x"] + wrap["w"])) if locale == "en" else (wrap["x"] - (toggle["x"] + toggle["w"]))
                    self.assertLessEqual(gap, 8 + TOLERANCE, f"فراغ زائد بين الحقل والزر: {gap}px")
                    self.assertAlmostEqual(wrap["w"] + toggle["w"] + gap, row["w"], delta=TOLERANCE)

    def test_toggle_does_not_overlap_the_field_and_matches_its_height(self):
        for locale, path in (("ar", "/login/"), ("en", "/en/login/")):
            with self.subTest(locale=locale):
                page = self.open(path, locale, 1400)
                field, toggle = self.box(page, PASSWORD), self.box(page, ".uas-pw > [data-pw-toggle]")
                overlap = min(field["x"] + field["w"], toggle["x"] + toggle["w"]) - max(field["x"], toggle["x"])
                self.assertLessEqual(overlap, TOLERANCE, "الزر يتراكب مع الحقل")
                self.assertAlmostEqual(toggle["h"], field["h"], delta=1.5, msg="الزر بارتفاع الحقل")
