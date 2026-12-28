"""لقطات design-system/screens/ من التطبيق الحي ببيانات تجريبية. متخطّى إلا بطلب صريح:
UPDATE_DESIGN_SCREENS=1 python manage.py test tests.ui.browser.test_design_screens
"""
import os
from io import BytesIO
from pathlib import Path
from unittest import skipUnless

from django.urls import reverse
from PIL import Image

from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset

SCREENS = Path(__file__).resolve().parents[3] / "design-system" / "screens"
DESKTOP, MOBILE = (1280, 800), (390, 844)


@skipUnless(os.environ.get("UPDATE_DESIGN_SCREENS") == "1", "يُشغَّل فقط لتحديث لقطات نظام التصميم")
@FAST_HASHER
class DesignScreens(BrowserTestCase):
    def shoot(self, name, path, size=DESKTOP, user="head1", locale="ar", dark=False, dialog=None):
        cookies = [session_cookie(self.demo.users[user], self.live_server_url)] if user else None
        page = self.new_context(width=size[0], height=size[1], locale=locale, dark=dark, cookies=cookies, scale=2).new_page()
        page.goto(self.live_server_url + ("/en" if locale == "en" else "") + path, wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        if dialog:
            page.locator(dialog).first.click()
            page.wait_for_selector("#uas-editor[open]")
        page.wait_for_timeout(400)
        # لوحة 256 لوناً: لقطة بضعف الكثافة بحجم مقبول في المستودع
        Image.open(BytesIO(page.screenshot())).convert("RGB").quantize(256, dither=Image.Dither.NONE).save(SCREENS / f"{name}.png", optimize=True)

    def test_update_screens(self):
        SCREENS.mkdir(exist_ok=True)
        self.demo = build_demo_dataset()
        engagement = reverse("engagements:engagement_detail", args=[self.demo.engagements[0].pk])
        finding = reverse("findings:finding_detail", args=[self.demo.findings[0].pk])
        followup = reverse("findings:followup_list")
        self.shoot("login-light", reverse("accounts:login"), user=None)
        self.shoot("login-dark", reverse("accounts:login"), user=None, dark=True)
        self.shoot("dashboard-light", reverse("core:dashboard"))
        self.shoot("dashboard-dark", reverse("core:dashboard"), dark=True)
        self.shoot("list-light", followup)
        self.shoot("list-dark", followup, dark=True)
        self.shoot("list-english", followup, locale="en")
        self.shoot("detail-engagement", engagement)
        self.shoot("detail-finding", finding)
        self.shoot("dialog-form", engagement, dialog=f"a[data-editor][href='{reverse('engagements:engagement_edit', args=[self.demo.engagements[0].pk])}']")
        self.shoot("form-page", reverse("findings:finding_edit", args=[self.demo.edit_finding.pk]), user="aud1")
        self.shoot("list-row-actions", reverse("tasks:my_tasks"), user="aud1")
        self.shoot("kanban", reverse("tasks:my_tasks") + "?view=board", user="aud1")
        self.shoot("list-periodic", reverse("periodic_review:list"))
        self.shoot("list-advances", reverse("periodic_review:advances"))
        register = reverse("correspondence:entry_list")
        self.shoot("register-light", register)
        self.shoot("register-dark", register, dark=True)
        self.shoot("register-english", register, locale="en")
        self.shoot("detail-incoming", reverse("correspondence:entry_detail", args=[self.demo.mail[0].pk]))
        self.shoot("detail-outgoing", reverse("correspondence:entry_detail", args=[self.demo.letters[1].pk]))
        self.shoot("register-gaps", reverse("correspondence:gap_list"))
        self.shoot("detail-template", reverse("correspondence:template_detail", args=[self.demo.template_versions[0].pk]))
        self.shoot("form-incoming", reverse("correspondence:incoming_create"))
        self.shoot("mobile-register", register, size=MOBILE)
        self.shoot("mobile-dashboard", reverse("core:dashboard"), size=MOBILE)
        self.shoot("mobile-list", followup, size=MOBILE)
        self.shoot("mobile-detail-dark", finding, size=MOBILE, dark=True)
