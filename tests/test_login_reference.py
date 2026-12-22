"""حارس مطابقة صفحة تسجيل الدخول مع التصميم المرجعي المعتمد (tasks/plan-login-reference.md).

يفشل عند غياب أي عنصر من عناصر المرجع: ترويسة البطاقة الجديدة، أيقونات الحقول،
ملاحظة المصادقة الثنائية، لوحة الهوية بالشعار المجسّم والمزايا، وتذييل الإصدار بنافذته التفسيرية.
"""
from pathlib import Path

from django.conf import settings
from django.test import Client, SimpleTestCase, TestCase


class LoginReferenceArTests(TestCase):
    def test_card_header_order_and_lead(self):
        r = self.client.get("/login/")
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("uas-auth__eyebrow", body)
        self.assertIn("أدخل بيانات حسابك للمتابعة.", body)
        self.assertLess(body.index("uas-auth__eyebrow"), body.index("<h1"))

    def test_field_icons_present(self):
        body = self.client.get("/login/").content.decode()
        self.assertEqual(body.count("uas-icwrap"), 2)

    def test_totp_security_note(self):
        body = self.client.get("/login/").content.decode()
        self.assertIn("uas-auth__secnote", body)
        self.assertIn("سيُطلب منك رمز المصادقة الثنائية", body)

    def test_submit_has_loading_state(self):
        body = self.client.get("/login/").content.decode()
        self.assertIn("data-loading", body)
        self.assertIn("data-loading-label", body)
        self.assertIn("data-btn-text", body)

    def test_error_alert_keeps_generic_message(self):
        r = self.client.post("/login/", {"username": "x", "password": "y"})
        self.assertIn("uas-auth__error", r.content.decode())
        self.assertIn("اسم المستخدم أو كلمة المرور غير صحيح", r.content.decode())


class LoginReferencePanelTests(TestCase):
    def test_panel_has_mark_and_three_feats(self):
        body = self.client.get("/login/").content.decode()
        self.assertRegex(body, r'<svg class="uas-auth__mark"[^>]*aria-hidden="true"><use href="/static/img/logo-3d[^"]*\.svg[^"]*#mark"/></svg>')
        self.assertIn("uas-auth__feats", body)
        self.assertIn("تخطيط مبني على المخاطر", body)
        self.assertIn("ملاحظات وتوصيات موثّقة بالأدلة", body)
        self.assertIn("ابقَ على اطلاع بحالة مهامك", body)
        self.assertIn("uas-auth__accent", body)

    def test_panel_no_image_filter_needed(self):
        body = self.client.get("/login/").content.decode()
        panel = body.split('class="uas-auth__panel"')[1].split("</aside>")[0]
        self.assertNotIn("<img", panel)


class LoginReferenceFooterTests(TestCase):
    def test_version_button_with_popover(self):
        body = self.client.get("/login/").content.decode()
        self.assertIn("uas-auth__vbtn", body)
        self.assertIn('aria-expanded="false"', body)
        self.assertIn("uas-auth__vpop", body)
        self.assertIn("hidden", body)
        self.assertIn("ما معنى رقم الإصدار؟", body)
        self.assertIn(f"v{settings.APP_VERSION}", body)

    def test_footer_keeps_tag_and_official_link(self):
        body = self.client.get("/login/").content.decode()
        self.assertIn("uas-auth__tag", body)
        self.assertIn("محدود التداول", body)
        self.assertIn("https://alsaqi.iq", body)

    def test_lang_pill_class(self):
        body = self.client.get("/login/").content.decode()
        self.assertIn("uas-auth__lang", body)


class LoginReferenceEnTests(TestCase):
    def test_english_page_renders_reference_elements(self):
        r = self.client.get("/en/login/")
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("uas-auth__eyebrow", body)
        self.assertIn("Enter your account credentials to continue.", body)
        self.assertIn("You will be asked for your two-factor authentication code", body)
        self.assertIn("Risk-based planning", body)
        self.assertIn("What does the version number mean?", body)
        self.assertIn(f"v{settings.APP_VERSION}", body)


class LoginReferenceSpriteTests(TestCase):
    def test_new_sprite_icons_defined(self):
        sprite = (Path(settings.BASE_DIR) / "templates" / "components" / "_icons.html").read_text(encoding="utf-8")
        for name in ("lock", "crosshair", "circle-alert"):
            self.assertIn(f'id="i-{name}"', sprite)


class LoginReferenceCssGuardsTests(SimpleTestCase):
    """حارسا إصلاحا مراجعة Codex: خروج الشعار المجسّم من تدفق الشبكة، وتباين لون التمييز في الداكن."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        root = Path(settings.BASE_DIR)
        cls.app_css = (root / "static" / "css" / "app.css").read_text(encoding="utf-8")
        cls.tokens = (root / "static" / "css" / "tokens.css").read_text(encoding="utf-8")

    def test_mark_excluded_from_panel_grid_flow(self):
        self.assertIn(".uas-auth__panel>*:not(.uas-auth__mark){position:relative}", self.app_css)
        mark_rule = self.app_css.split(".uas-auth__mark{")[1].split("}")[0]
        self.assertIn("position:absolute", mark_rule)

    def test_panel_accent_has_dark_mode_token(self):
        light = self.tokens.split('[data-theme="dark"]')[0]
        dark = self.tokens.split('[data-theme="dark"]')[1]
        self.assertIn("--color-panel-accent", light)
        self.assertIn("--color-panel-accent", dark)
        self.assertIn(".uas-auth__accent{color:var(--color-panel-accent)}", self.app_css)


class LoginReferenceLangPillTests(TestCase):
    """حارس موضع مبدّل اللغة وتباينه: حبّاب شفاف بحد فاتح داخل لوحة الهوية (desired.png)."""

    def test_lang_pill_inside_brand_panel_not_before_main(self):
        body = self.client.get("/login/").content.decode()
        self.assertLess(body.index('class="uas-auth__panel"'), body.index("uas-auth__lang"))
        self.assertLess(body.index("uas-auth__lang"), body.index("</aside>"))

    def test_lang_pill_switches_to_english_and_back(self):
        ar = self.client.get("/login/").content.decode()
        self.assertIn('hreflang="en"', ar)
        en = self.client.get("/en/login/").content.decode()
        self.assertIn('hreflang="ar"', en)
        self.assertIn("العربية", en)

    def test_mobile_lang_link_in_footer_meta(self):
        body = self.client.get("/login/").content.decode()
        meta = body.split('class="uas-auth__meta"')[1].split("</footer>")[0]
        self.assertIn("uas-auth__mlang", meta)
        self.assertIn('hreflang="en"', meta)


class LoginReferenceCssReferenceMatchTests(SimpleTestCase):
    """حارس مطابقة CSS مع المرجع: حبّاب اللغة الشفاف، تذييل بلا خلفية، شعار خارج البطاقة، ورابط لغة للجوال."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        root = Path(settings.BASE_DIR)
        cls.app_css = (root / "static" / "css" / "app.css").read_text(encoding="utf-8")
        cls.tokens = (root / "static" / "css" / "tokens.css").read_text(encoding="utf-8")

    def test_lang_pill_is_transparent_with_hairline_border(self):
        rule = self.app_css.split(".uas-auth__lang a{")[1].split("}")[0]
        self.assertIn("color:var(--primary-foreground)", rule)
        self.assertIn("border:1px solid var(--color-panel-hairline)", rule)
        self.assertNotIn("background:var(--color-surface)", rule)
        self.assertNotIn("box-shadow", rule)

    def test_lang_pill_hover_keeps_foreground_over_generic_link_hover(self):
        """حارس ملاحظة Codex: .uas-auth a:hover لا يجوز أن يستبدل لون نص الحبّاب فوق التدرج."""
        hover = self.app_css.split(".uas-auth__lang a:hover{")[1].split("}")[0]
        self.assertIn("color:var(--primary-foreground)", hover)

    def test_lang_pill_positioned_on_brand_panel(self):
        self.assertIn(".uas-auth__panel>div.uas-auth__lang{position:absolute", self.app_css)
        rule = self.app_css.split(".uas-auth__panel>div.uas-auth__lang{")[1].split("}")[0]
        self.assertIn("inset-inline-end", rule)
        self.assertIn("top:", rule)

    def test_lang_pill_rule_outweighs_panel_flow_rule(self):
        """قاعدة تدفق اللوحة :not(.uas-auth__mark) يجب ألا تلغي تموضع الحبّاب المطلق."""
        self.assertLess(
            self.app_css.index(".uas-auth__panel>div.uas-auth__lang{position:absolute"),
            self.app_css.index(".uas-auth__panel>*:not(.uas-auth__mark){position:relative}"),
        )

    def test_panel_hairline_token_defined(self):
        self.assertIn("--color-panel-hairline:", self.tokens)

    def test_footer_rule_has_no_background(self):
        rule = self.app_css.split(".uas-auth__foot{")[1].split("}")[0]
        self.assertNotIn("background", rule)
        self.assertNotIn("border-top", rule)

    def test_mobile_lang_link_visible_only_on_small_screens(self):
        base = self.app_css.split(".uas-auth__mlang{")[1].split("}")[0]
        self.assertIn("display:none", base)
        block = next(
            c for c in self.app_css.split("@media(max-width:900px){")[1:]
            if ".uas-auth__panel{display:none}" in c.split("@media")[0]
        )
        self.assertIn(".uas-auth__mlang{display:inline-flex", block)

    def test_logo_outside_the_card_box(self):
        body = Client().get("/login/").content.decode()
        self.assertLess(body.index("uas-auth__logo"), body.index('class="uas-auth__box"'))


class LoginReferenceCacheBustingTests(TestCase):
    """حارس سبب جذر: روابط الأصول ترتبط بـ APP_VERSION حتى يكسر رفعُه كاشَ المتصفح."""

    def test_css_and_js_urls_carry_app_version(self):
        body = self.client.get("/login/").content.decode()
        self.assertIn(f"css/tokens.css?v={settings.APP_VERSION}", body)
        self.assertIn(f"css/app.css?v={settings.APP_VERSION}", body)
        self.assertIn(f"js/app.js?v={settings.APP_VERSION}", body)
