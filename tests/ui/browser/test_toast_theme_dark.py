"""زر إغلاق الإشعار، وسلاسة تبديل المظهر، وانفصال الأسطح في الوضع الداكن."""
from django.contrib.auth import get_user_model

from tests.test_review_rest_ui import TOKENS_CSS, _contrast, _token
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_chart_and_select import RenderCase
from tests.ui.browser.test_matrix import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset

TOAST = (
    "<div class='uas-toast alert alert-success' role='status'>{}"
    "<button type='button' class='uas-toast__close'><span aria-hidden='true'>×</span></button></div>"
)


class ToastCloseTests(RenderCase):
    def test_close_button_is_centered_and_clear_of_the_text(self):
        for name, text in (("سطر", "تم تنفيذ الإجراء بنجاح."), ("أسطر", "تعذّر إكمال الإجراء لأن السجل عُدّل من مستخدم آخر. " * 4)):
            for width in (360, 700):
                with self.subTest(text=name, width=width):
                    pg = self.render(TOAST.format(text), width)
                    m = pg.evaluate("""() => {
                        const box = e => e.getBoundingClientRect(), t = document.querySelector('.uas-toast');
                        const r = document.createRange(); r.selectNodeContents(t.firstChild);
                        const mid = b => b.top + b.height / 2;
                        return {toast: mid(box(t)), close: mid(box(t.querySelector('button'))), text: mid(r.getBoundingClientRect()),
                                gap: r.getBoundingClientRect().left - box(t.querySelector('button')).right,
                                size: box(t.querySelector('button')).height};
                    }""")
                    self.assertAlmostEqual(m["close"], m["toast"], delta=1)
                    self.assertAlmostEqual(m["text"], m["toast"], delta=1.5)
                    self.assertGreaterEqual(m["gap"], 0, "زر الإغلاق يغطي النص")
                    self.assertGreaterEqual(m["size"], 44)


@FAST_HASHER
class ThemeSwitchTests(RenderCase):
    def test_switch_is_one_page_fade_not_a_transition_per_element(self):
        build_demo_dataset()
        cookie = session_cookie(get_user_model().objects.get(username="head1"), self.live_server_url)
        pg = self.new_context(width=1440, height=900, locale="ar", cookies=[cookie]).new_page()
        pg.goto(f"{self.live_server_url}/", wait_until="networkidle")
        pg.evaluate("localStorage.setItem('uas-theme', 'light')")
        pg.reload(wait_until="networkidle")
        running = pg.evaluate("""async () => {
            document.querySelector('#theme-toggle').click();
            await new Promise(r => setTimeout(r, 100));
            const all = document.getAnimations();
            return {perElement: all.filter(a => a instanceof CSSTransition).length,
                    page: all.filter(a => (a.effect.pseudoElement || '').startsWith('::view-transition')).length};
        }""")
        self.assertEqual(running["perElement"], 0)
        self.assertGreater(running["page"], 0)
        pg.wait_for_timeout(500)
        self.assertEqual(pg.evaluate("[document.documentElement.dataset.theme, document.documentElement.classList.contains('uas-theme-anim')]"), ["dark", False])


class DarkSurfaceTests(RenderCase):
    def test_surfaces_borders_and_button_text_stand_apart(self):
        dark = TOKENS_CSS.read_text(encoding="utf-8").split('[data-theme="dark"]{', 1)[1]
        bg, card = _token(dark, "dark-bg"), _token(dark, "dark-card")
        self.assertGreaterEqual(_contrast(card, bg), 1.2, "البطاقة لا تنفصل عن الخلفية")
        self.assertGreaterEqual(_contrast(_token(dark, "dark-border"), card), 1.9, "حدود البطاقة شبه غائبة")
        self.assertGreaterEqual(_contrast(_token(dark, "primary-foreground"), _token(dark, "dark-primary")), 7.0)
        self.assertGreaterEqual(_contrast(_token(dark, "dark-muted"), card), 7.0)


class ButtonContrastTests(RenderCase):
    def test_text_is_readable_at_rest_and_on_hover(self):
        for theme in ("light", "dark"):
            for variant in ("primary", "destructive"):
                pg = self.render(f"<button type='button' class='btn' data-variant='{variant}'>حفظ</button>", theme=theme)
                button = pg.locator(".btn")
                for state in ("rest", "hover"):
                    with self.subTest(theme=theme, variant=variant, state=state):
                        if state == "hover":
                            button.hover()
                        pg.wait_for_timeout(300)  # انتهاء انتقال الخلفية (150ms)
                        text, background = button.evaluate("""e => { const c = getComputedStyle(e);
                            return [c.color, c.backgroundColor].map(v => '#' + v.match(/^rgb\\((.*)\\)$/)[1].split(', ').map(n => (+n).toString(16).padStart(2, '0')).join('')); }""")
                        self.assertGreaterEqual(_contrast(text, background), 4.5)
