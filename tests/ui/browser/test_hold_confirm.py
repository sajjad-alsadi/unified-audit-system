"""الضغط المطوّل للتأكيد في متصفح حقيقي: كل نموذج data-hold-confirm في النظام، بالفأرة ولوحة المفاتيح واللمس.

الطلبات تُلتقط ولا تصل إلى الخادم: المقيس هنا متى يُرسل النموذج، لا ما يفعله الخادم به.
"""
import re
import tempfile
from pathlib import Path

from django.test import override_settings
from django.urls import resolve, reverse
from django.utils import timezone, translation

from apps.correspondence import outgoing
from apps.correspondence.models import Entry, TemplateVersion
from apps.correspondence.numbering import set_opening_number
from tests.test_correspondence_outgoing import letter_data, other_pdf, seen_now
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER
from tests.ui.fixtures import _user, build_demo_dataset

TEMPLATES = Path(__file__).resolve().parents[3] / "templates"
HOLD_FORM = re.compile(r"""<form[^>]*action="{% url '([\w:]+)'[^>]*data-hold-confirm""")
OPEN = "form => { for (let node = form; node; node = node.parentElement) if (node.tagName === 'DETAILS') node.open = true; }"
FILL = "form => form.querySelectorAll('input:not([type=hidden]),textarea').forEach(field => { field.value = 'سبب تجريبي'; })"
# النص ظاهر كاملاً: داخل الشاشة، ولا يقصه أصل ذو overflow (إلا إن كان في الطبقة العليا)، ولا يغطي الزر
HINT = """button => {
  const hint = button.closest('form').querySelector('.uas-hold__hint');
  if (!hint) return false;
  const box = hint.getBoundingClientRect(), own = button.getBoundingClientRect();
  const inside = (r, l, t, w, h) => r.left >= l - 1 && r.top >= t - 1 && r.right <= w + 1 && r.bottom <= h + 1;
  let whole = box.width > 0 && hint.scrollWidth <= hint.clientWidth + 1 && inside(box, 0, 0, document.documentElement.clientWidth, innerHeight);
  if (!hint.matches(':popover-open'))
    for (let node = hint.parentElement; node && node !== document.body; node = node.parentElement) {
      const clip = node.getBoundingClientRect();
      if (getComputedStyle(node).overflow !== 'visible' && !inside(box, clip.left, clip.top, clip.right, clip.bottom)) whole = false;
    }
  const apart = box.bottom <= own.top || box.top >= own.bottom || box.right <= own.left || box.left >= own.right;
  return whole && apart && hint.textContent === button.closest('form').dataset.holdConfirm;
}"""

COUNT_DIALOGS = """() => {
  const dialog = document.getElementById("uas-confirm"), show = dialog.showModal;
  window.opened = 0;
  dialog.showModal = function () { window.opened++; show.call(dialog); };
}"""


@FAST_HASHER
@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class HoldConfirmTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        from apps.rcm.models import RcmTemplateVersion
        from apps.reports.models import AnnualAuditOpinion, PeriodicReport, ReportCorrection
        from apps.txn_analysis.models import SuggestedExemption, TxnBatch, TxnRecord, TxnRule
        from apps.workpapers.models import EvidenceFile

        data = build_demo_dataset()
        users = data.users
        head, author, admin = users["head1"], users["aud1"], users["sys1"]
        paper = data.edit_workpaper
        EvidenceFile.objects.create(
            workpaper=paper, file="x/a.pdf", original_filename="sample.pdf", size_bytes=10, sha256="0" * 64, uploaded_by=author, pan_attestation=True,
        )
        version = RcmTemplateVersion.objects.first()
        RcmTemplateVersion.objects.filter(pk=version.pk).update(state="reviewed")
        batch = TxnBatch.objects.first()
        SuggestedExemption.objects.create(
            batch=batch, record=TxnRecord.objects.filter(batch=batch).first(), rule_code="amount_threshold", rule_version=1, detail="تجريبي",
        )
        TxnRule.objects.create(code="amount_threshold", version_no=90, amount_threshold=5, created_by=author)
        enabled = TxnRule.objects.create(code="amount_threshold", version_no=91, amount_threshold=5, created_by=author)
        TxnRule.objects.filter(pk=enabled.pk).update(is_enabled=True, approved_by=head)
        annual = PeriodicReport.objects.get(report_type="annual_internal_audit")
        AnnualAuditOpinion.objects.create(report=annual, body="نص تجريبي", prepared_by=users["sup1"])
        approving, issuing = (PeriodicReport.objects.get(report_type=kind) for kind in ("quarterly", "engagement_results"))
        PeriodicReport.objects.filter(pk=approving.pk).update(state="under_review", created_by=author, reviewed_by=users["sup1"])
        PeriodicReport.objects.filter(pk=issuing.pk).update(state="approved", reviewed_by=users["sup1"], approved_by=head)
        set_opening_number("outgoing", 39, actor=head, ip="127.0.0.1")
        pending, approved = self.letter(author), self.letter(author)
        outgoing.approve(
            approved.pk, **seen_now(approved), actor=head, ip="127.0.0.1",
        )
        _user(data, "head2", "head", "وكيل المدير", head_title="deputy")
        corrected = PeriodicReport.objects.get(report_type="department_monthly")
        PeriodicReport.objects.filter(pk=corrected.pk).update(state="issued", created_by=author, reviewed_by=users["sup1"], approved_by=head)
        ReportCorrection.objects.create(
            report=corrected, reason="تجريبي", submitted_by=users["head2"], content={}, content_sha256="0" * 64, base_version_no=0
        )
        template_draft = data.template_versions[0]  # كتبها head1، فيفعّلها غيره
        TemplateVersion.objects.filter(pk=template_draft.pk).update(previewed_at=timezone.now())
        report, users_page = "reports:report_detail", ("accounts:admin_users", None)
        # نموذج الضغط المطوّل ← من يراه وصفحته
        self.places = {
            "accounts:admin_user_mfa_reset": (admin, *users_page),
            "accounts:admin_user_force_password_change": (admin, *users_page),
            "accounts:admin_user_deactivate": (admin, *users_page),
            "correspondence:approve": (head, "correspondence:entry_detail", pending.pk),
            "correspondence:cancel": (head, "correspondence:entry_detail", approved.pk),
            "correspondence:file_withdraw": (head, "correspondence:entry_detail", pending.pk),
            "correspondence:template_activate": (users["head2"], "correspondence:template_detail", template_draft.pk),
            "findings:finding_archive": (author, "findings:finding_detail", data.edit_finding.pk),
            "rcm:version_approve": (head, "rcm:version_detail", version.pk),
            "reports:report_approve": (head, report, approving.pk),
            "reports:report_issue": (head, report, issuing.pk),
            "reports:correction_approve": (head, report, corrected.pk),
            "reports:annual_opinion_approve": (head, report, annual.pk),
            "txn_analysis:exemption_convert": (head, "txn_analysis:batch_detail", batch.pk),
            "txn_analysis:rule_approve": (head, "txn_analysis:rule_list", None),
            "txn_analysis:rule_disable": (head, "txn_analysis:rule_list", None),
            "workpapers:evidence_withdraw": (author, "workpapers:workpaper_detail", paper.pk),
        }
        self.cookies = {}

    def letter(self, author):
        who = {"actor": author, "ip": "127.0.0.1"}
        entry = outgoing.create_ready(letter_data(), other_pdf(), pan_attestation=True, **who)
        outgoing.submit(entry.pk, **seen_now(entry), **who)
        return entry

    def open(self, name, *, width=1280, locale="ar", fill=True, **options):
        """صفحة النموذج وزرّه والطلبات التي أرسلها المتصفح."""
        user, page_name, pk = self.places[name]
        if user.pk not in self.cookies:
            self.cookies[user.pk] = session_cookie(user, self.live_server_url)
        page = self.new_page(cookies=[self.cookies[user.pk]], width=width, locale=locale, **options)
        posts = []

        def capture(route):
            if route.request.method != "POST":
                return route.fallback()
            posts.append(route.request.url)
            route.fulfill(status=204, body="")

        page.route("**/*", capture)
        with translation.override(locale):
            page.goto(self.live_server_url + reverse(page_name, args=[pk] if pk else []), wait_until="networkidle")
            forms = page.locator("form[data-hold-confirm]")
            actions = forms.evaluate_all("forms => forms.map(form => form.getAttribute('action'))")
            form = forms.nth([resolve(action).view_name for action in actions].index(name))
        form.evaluate(OPEN)
        if fill:
            form.evaluate(FILL)
        button = form.locator("button")
        # في وسط الشاشة وبلا تمرير متدرّج: لا يغطيه الشريط السفلي ولا يتحرك من تمرير المتصفح الآلي
        button.evaluate("button => button.scrollIntoView({block: 'center', behavior: 'instant'})")
        return page, button, posts

    def probe(self, name, **options):
        """نقرة قصيرة ثم ضغط كامل بالفأرة، مع قياس الزر والنص أثناءه."""
        page, button, posts = self.open(name, **options)
        button.click(delay=120)
        page.wait_for_timeout(250)
        result = {"short_click": len(posts)}
        button.hover()
        page.wait_for_timeout(200)
        before = button.bounding_box()
        page.mouse.down()
        page.wait_for_timeout(700)
        held = button.bounding_box()
        result["moved"] = max(abs(held[side] - before[side]) for side in before)
        result["hint"] = button.evaluate(HINT)
        page.wait_for_timeout(700)
        page.mouse.up()
        page.wait_for_timeout(250)
        result["full_hold"] = len(posts)
        page.context.close()
        return result

    def test_every_place_is_listed(self):
        found = {name for path in TEMPLATES.rglob("*.html") for name in HOLD_FORM.findall(path.read_text(encoding="utf-8"))}
        total = sum(len(re.findall(r"<form[^>]*data-hold-confirm", path.read_text(encoding="utf-8"))) for path in TEMPLATES.rglob("*.html"))
        self.assertEqual((found, total), (set(self.places), len(self.places)))

    def test_mouse_hold_in_every_place(self):
        for name in self.places:
            for width in (1280, 390):
                for locale in ("ar", "en"):
                    with self.subTest(form=name, width=width, locale=locale):
                        result = self.probe(name, width=width, locale=locale)
                        self.assertLessEqual(result.pop("moved"), 1)  # بكسل الضغط
                        self.assertEqual(result, {"short_click": 0, "hint": True, "full_hold": 1})

    def test_the_consequence_goes_above_when_there_is_no_room_below(self):
        page, button, posts = self.open("workpapers:evidence_withdraw", height=600)
        button.evaluate("button => button.scrollIntoView({block: 'end', behavior: 'instant'})")
        button.hover()
        page.mouse.down()
        page.wait_for_timeout(400)
        self.assertTrue(button.evaluate(HINT))
        hint, own = page.locator(".uas-hold__hint.is-holding").bounding_box(), button.bounding_box()
        self.assertLessEqual(hint["y"] + hint["height"], own["y"])
        page.mouse.up()
        self.assertEqual(posts, [])

    def test_an_empty_required_reason_is_shown_and_never_skips_the_hold(self):
        for name in ("accounts:admin_user_mfa_reset", "correspondence:cancel"):
            with self.subTest(form=name):
                page, button, posts = self.open(name, fill=False)
                field = button.locator("xpath=ancestor::form").locator("[name=reason]")
                button.hover()
                page.mouse.down()
                page.wait_for_timeout(3300)  # أطول من مهلة تمييز نقرة المؤشر
                page.mouse.up()
                page.wait_for_timeout(200)
                self.assertEqual(posts, [])
                self.assertTrue(field.evaluate("field => field === document.activeElement && !field.validity.valid"))  # رسالة المتصفح على الحقل
                self.assertFalse(page.locator("#uas-confirm").is_visible())
                field.fill("سبب تجريبي")
                button.click(delay=120)  # الضغط الفاشل لا يفتح باب الإرسال بنقرة
                page.wait_for_timeout(250)
                self.assertEqual(posts, [])

    def test_keyboard_hold_and_enter_in_the_reason(self):
        page, button, posts = self.open("accounts:admin_user_mfa_reset")
        for key in ("Enter", "Space"):
            button.focus()
            page.keyboard.press(key, delay=100)
            page.wait_for_timeout(150)
        self.assertEqual(posts, [])
        page.keyboard.down("Enter")
        page.wait_for_timeout(500)
        page.keyboard.press("Escape")
        page.wait_for_timeout(1000)
        page.keyboard.up("Enter")
        self.assertEqual(posts, [])
        page.keyboard.down("Space")
        page.wait_for_timeout(1500)
        page.keyboard.up("Space")
        page.wait_for_timeout(200)
        self.assertEqual(len(posts), 1)

        page, button, posts = self.open("accounts:admin_user_mfa_reset", fill=False)
        field = button.locator("xpath=ancestor::form").locator("[name=reason]")
        dialog = page.locator("#uas-confirm")
        for reason, sent in (("", 0), ("سبب تجريبي", 1)):  # Enter في الحقل يفتح نافذة التأكيد ولا يرسل
            field.fill(reason)
            field.press("Enter")
            dialog.wait_for()
            self.assertEqual(posts, [])
            dialog.locator("[data-confirm-ok]").click()
            page.wait_for_timeout(250)
            self.assertEqual(len(posts), sent)

    def keep_pressed(self, page, key, milliseconds):
        """مفتاح مضغوط باستمرار: يكرره النظام كل 40ms (نداء keyboard.down وحده لا يكرر)."""
        for _ in range(milliseconds // 40):
            page.keyboard.down(key)
            page.wait_for_timeout(40)

    def test_keyboard_hold_stops_when_the_button_loses_the_user(self):
        away = {
            "Tab": lambda page: page.keyboard.press("Tab"),
            "blur": lambda page: page.evaluate("document.activeElement.blur()"),
            "window": lambda page: page.evaluate("window.dispatchEvent(new Event('blur'))"),
            "hidden": lambda page: page.evaluate("document.dispatchEvent(new Event('visibilitychange'))"),
        }
        for key in ("Enter", "Space"):
            for name, leave in away.items():
                with self.subTest(key=key, leave=name):
                    page, button, posts = self.open("accounts:admin_user_mfa_reset")
                    button.focus()
                    page.keyboard.down(key)
                    page.wait_for_timeout(150)
                    leave(page)
                    page.wait_for_timeout(100)
                    still = page.locator(".uas-hold__hint.is-holding").count()
                    page.keyboard.up(key)
                    page.wait_for_timeout(1400)
                    self.assertEqual({"still_holding": still, "posts": len(posts)}, {"still_holding": 0, "posts": 0})
                    page.context.close()

    def test_a_key_kept_down_does_nothing_after_the_hold(self):
        page, button, posts = self.open("accounts:admin_user_mfa_reset", fill=False)
        page.evaluate(COUNT_DIALOGS)
        for key in ("Enter", "Space"):
            with self.subTest(key=key):
                field = button.locator("xpath=ancestor::form").locator("[name=reason]")
                button.focus()
                self.keep_pressed(page, key, 2400)
                self.assertTrue(field.evaluate("field => field === document.activeElement"))
                self.assertEqual(field.input_value(), "")
                self.assertEqual(page.evaluate("window.opened"), 0)
                page.keyboard.up(key)
                self.assertEqual(posts, [])
        page.keyboard.press("a")  # بعد رفع المفتاح تعود الكتابة وEnter كالمعتاد
        page.keyboard.press("Space")
        self.assertEqual(field.input_value(), "a ")
        page.keyboard.press("Enter")
        page.locator("#uas-confirm").wait_for()

    def roll_over_from_tab(self, page, button, key):
        """Tab ما زال مضغوطاً حين يبدأ الضغط على الزر، ثم يُرفع والمفتاح باقٍ."""
        button.focus()
        page.keyboard.press("Shift+Tab")
        page.keyboard.down("Tab")
        self.assertTrue(button.evaluate("button => button === document.activeElement"))
        page.keyboard.down(key)
        page.wait_for_timeout(60)
        page.keyboard.up("Tab")

    def test_releasing_another_key_does_not_free_the_kept_one(self):
        for key in ("Enter", "Space"):
            with self.subTest(key=key):
                page, button, posts = self.open("accounts:admin_user_mfa_reset", fill=False)
                page.evaluate(COUNT_DIALOGS)
                self.roll_over_from_tab(page, button, key)
                self.keep_pressed(page, key, 2400)
                field = button.locator("xpath=ancestor::form").locator("[name=reason]")
                self.assertEqual((page.evaluate("window.opened"), field.input_value(), posts), (0, "", []))
                # ضاع حدث الرفع (غادر المستخدم النافذة والمفتاح مضغوط): الضغطة الجديدة تعمل
                page.evaluate("window.addEventListener('keyup', event => event.stopImmediatePropagation(), {capture: true, once: true})")
                page.keyboard.up(key)
                field.fill("سبب تجريبي")
                button.focus()
                self.keep_pressed(page, key, 1700)
                page.keyboard.up(key)
                page.wait_for_timeout(200)
                self.assertEqual(len(posts), 1)

    def test_scrolling_moves_the_consequence_and_keeps_the_hold(self):
        for milliseconds, sent in ((100, 0), (1100, 0), (1700, 1)):
            with self.subTest(milliseconds=milliseconds):
                page, button, posts = self.open("workpapers:evidence_withdraw", height=600)
                page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
                self.assertGreater(button.bounding_box()["y"], 600)
                button.focus()  # تمرير متدرّج إلى الزر ما زال جارياً
                page.keyboard.down("Enter")
                page.wait_for_timeout(milliseconds // 2)
                page.evaluate("document.querySelector('.uas-tablewrap').dispatchEvent(new Event('scroll'))")
                page.wait_for_timeout(milliseconds // 2)
                if milliseconds == 1100:
                    self.assertTrue(button.evaluate(HINT))
                    hint, own = page.locator(".uas-hold__hint.is-holding").bounding_box(), button.bounding_box()
                    self.assertLessEqual(min(abs(hint["y"] - own["y"] - own["height"]), abs(own["y"] - hint["y"] - hint["height"])), 9)
                page.keyboard.up("Enter")
                page.wait_for_timeout(200)
                self.assertEqual(len(posts), sent)
                page.context.close()
        page, button, posts = self.open("workpapers:evidence_withdraw", height=600)  # الفأرة: ابتعاد الزر عنها يلغي
        button.hover()
        page.mouse.down()
        page.wait_for_timeout(200)
        page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
        page.wait_for_timeout(1500)
        page.mouse.up()
        self.assertEqual(posts, [])

    def test_a_key_kept_down_does_not_submit_the_editor_it_opened(self):
        for rollover in (False, True):
            with self.subTest(rollover=rollover):
                self.keep_enter_into_the_editor(rollover)

    def keep_enter_into_the_editor(self, rollover):
        page, button, _ = self.open("txn_analysis:exemption_convert")
        page.unroute_all()
        posts = []
        page.on("request", lambda request: posts.append(request.url) if request.method == "POST" else None)
        if rollover:
            self.roll_over_from_tab(page, button, "Enter")
        else:
            button.focus()
        page.evaluate("""() => {
            window.leaked = 0;
            document.getElementById("uas-editor").addEventListener("keydown", event => { if (!event.defaultPrevented) window.leaked++; });
        }""")
        editor = page.locator("#uas-editor[open] form")
        for _ in range(100):
            if editor.is_visible():
                break
            self.keep_pressed(page, "Enter", 80)
        self.keep_pressed(page, "Enter", 1200)
        page.keyboard.up("Enter")
        self.assertTrue(editor.is_visible())
        self.assertEqual((page.evaluate("window.leaked"), len(posts)), (0, 1))

    def test_right_button_hold_does_not_submit(self):
        page, button, posts = self.open("workpapers:evidence_withdraw")
        button.hover()
        page.mouse.down(button="right")
        page.wait_for_timeout(1500)
        page.mouse.up(button="right")
        page.wait_for_timeout(200)
        self.assertEqual(posts, [])

    def test_the_consequence_describes_the_button(self):
        page, _, _ = self.open("accounts:admin_user_mfa_reset")
        described = page.locator("form[data-hold-confirm]").evaluate_all("""forms => forms.map(form => {
            const id = form.querySelector('button').getAttribute('aria-describedby');
            return !!id && document.querySelectorAll('#' + id).length === 1 && document.getElementById(id).textContent === form.dataset.holdConfirm;
        })""")
        self.assertGreater(len(described), 1)
        self.assertTrue(all(described))

    def test_touch_hold(self):
        page, button, posts = self.open("workpapers:evidence_withdraw", width=390)
        touch = page.context.new_cdp_session(page)
        touch.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
        box = button.bounding_box()
        point = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
        for milliseconds, sent in ((300, 0), (1500, 1)):
            touch.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
            page.wait_for_timeout(milliseconds)
            touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            page.wait_for_timeout(250)
            self.assertEqual(len(posts), sent)
