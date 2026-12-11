"""حارس مطابقة صفحة تسجيل الدخول مع التصميم المرجعي المعتمد (tasks/plan-login-reference.md).

يفشل عند غياب أي عنصر من عناصر المرجع: ترويسة البطاقة الجديدة، أيقونات الحقول،
ملاحظة المصادقة الثنائية، لوحة الهوية بالحلقات والمزايا، وتذييل الإصدار بنافذته التفسيرية.
"""
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, TestCase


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
    def test_panel_has_rings_and_three_feats(self):
        body = self.client.get("/login/").content.decode()
        self.assertIn("uas-auth__rings", body)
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
    """حارسا إصلاحا مراجعة Codex: خروج الحلقات من تدفق الشبكة، وتباين لون التمييز في الداكن."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        root = Path(settings.BASE_DIR)
        cls.app_css = (root / "static" / "css" / "app.css").read_text(encoding="utf-8")
        cls.tokens = (root / "static" / "css" / "tokens.css").read_text(encoding="utf-8")

    def test_rings_excluded_from_panel_grid_flow(self):
        self.assertIn(".uas-auth__panel>*:not(.uas-auth__rings){position:relative}", self.app_css)
        rings_rule = self.app_css.split(".uas-auth__rings{")[1].split("}")[0]
        self.assertIn("position:absolute", rings_rule)

    def test_panel_accent_has_dark_mode_token(self):
        light = self.tokens.split('[data-theme="dark"]')[0]
        dark = self.tokens.split('[data-theme="dark"]')[1]
        self.assertIn("--color-panel-accent", light)
        self.assertIn("--color-panel-accent", dark)
        self.assertIn(".uas-auth__accent{color:var(--color-panel-accent)}", self.app_css)
