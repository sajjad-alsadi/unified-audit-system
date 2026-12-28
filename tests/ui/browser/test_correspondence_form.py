"""شاشات سجل البريد في المتصفح: حجم الملفات، والحقل التابع لنوع الجهة، ونموذج سحب الملف من صفه."""
from django.urls import reverse

from apps.correspondence import entries, referrals
from apps.correspondence.models import Entry
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset


@FAST_HASHER
class IncomingUploadSizeTests(BrowserTestCase):
    def test_files_over_the_total_are_cleared_with_a_message(self):
        user = build_demo_dataset().users["head1"]
        page = self.new_page(cookies=[session_cookie(user, self.live_server_url)])
        for in_dialog in (False, True):
            with self.subTest(in_dialog=in_dialog):
                name = "entry_list" if in_dialog else "incoming_create"
                page.goto(self.live_server_url + reverse(f"correspondence:{name}"), wait_until="networkidle")
                if in_dialog:
                    page.locator(f"a[data-editor][href='{reverse('correspondence:incoming_create')}']").first.click()
                    page.wait_for_selector("#uas-editor[open] [name=files]")
                form = page.locator("form[data-max-bytes]")
                form.evaluate("form => form.setAttribute('data-max-bytes', '10')")
                form.locator("[name=subject]").fill("كتاب تجريبي")
                files = [{"name": f"{i}.txt", "mimeType": "text/plain", "buffer": b"123456"} for i in range(2)]
                form.locator("[name=files]").set_input_files(files)
                alert = form.locator("p.alert-error[role=alert]:visible")
                self.assertIn("مجموع الملفات", alert.inner_text())
                self.assertEqual(form.locator("[name=files]").evaluate("input => input.files.length"), 0)
                form.locator("[name=files]").set_input_files(files[:1])
                self.assertEqual(alert.count(), 0)
                self.assertEqual(form.locator("[name=files]").evaluate("input => input.files.length"), 1)
                self.assertEqual(form.locator("[name=subject]").input_value(), "كتاب تجريبي")


@FAST_HASHER
class PartyFieldTests(BrowserTestCase):
    """لا يظهر إلا حقل نوع الجهة المختار، ولا يضيع نص كُتب، ولا يُخفى حقل عليه خطأ."""

    def open(self, in_dialog):
        page, create = self.page, reverse("correspondence:incoming_create")
        page.goto(self.live_server_url + (reverse("correspondence:entry_list") if in_dialog else create), wait_until="networkidle")
        if in_dialog:
            page.locator(f"a[data-editor][href='{create}']").first.click()
            page.wait_for_selector("#uas-editor[open] [name=party_type]")
        return page.locator("form:has([name=party_type]):has([name=party_name])")

    def assertShown(self, form, entity, name):
        self.assertEqual(form.locator("[name=party_entity]").is_visible(), entity)
        self.assertEqual(form.locator("[name=party_name]").is_visible(), name)

    def setUp(self):
        super().setUp()
        self.data = build_demo_dataset()
        self.cookies = [session_cookie(self.data.users["head1"], self.live_server_url)]
        self.page = self.new_page(cookies=self.cookies)

    def test_field_follows_the_party_type_and_keeps_its_text(self):
        for in_dialog in (False, True):
            with self.subTest(in_dialog=in_dialog):
                form = self.open(in_dialog)
                kind = form.locator("[name=party_type]")
                self.assertShown(form, False, False)
                kind.select_option("external")
                self.assertShown(form, False, True)
                form.locator("[name=party_name]").fill("جهة تجريبية")
                kind.select_option("internal")
                self.assertShown(form, True, False)
                self.assertFalse(form.locator("#incoming_party_entity_helptext").is_visible())  # الشرط متحقق فلا يُذكر
                self.assertIsNone(form.locator("[name=party_entity]").get_attribute("aria-describedby"))
                kind.select_option("central_bank")
                self.assertShown(form, False, False)
                kind.select_option("external")
                self.assertEqual(form.locator("[name=party_name]").input_value(), "جهة تجريبية")

    def test_field_with_an_error_stays_visible(self):
        for in_dialog in (False, True):
            with self.subTest(in_dialog=in_dialog):
                form = self.open(in_dialog)
                form.locator("[name=party_type]").select_option("external")
                form.locator("[name=subject]").fill("كتاب تجريبي")
                form.locator("[name=no_file_reason]").fill("الأصل ورقي")
                form.locator(".uas-formbar button[type=submit]").first.click()
                form.locator("#incoming_party_name_error").wait_for()
                self.assertShown(form, False, True)
                form.locator("[name=party_type]").select_option("internal")
                self.assertShown(form, True, True)
                self.assertTrue(form.locator("#incoming_party_name_helptext").is_visible())  # ظهر لخطئه لا لنوعه
                described = form.locator("[name=party_name]").get_attribute("aria-describedby")
                self.assertEqual(described, "incoming_party_name_helptext incoming_party_name_error")
                form.locator("[name=party_type]").select_option("external")
                self.assertEqual(form.locator("[name=party_name]").get_attribute("aria-describedby"), "incoming_party_name_error")

    def test_both_fields_stay_without_scripts(self):
        context = self._browser.new_context(java_script_enabled=False)
        self.addCleanup(context.close)
        context.add_cookies(self.cookies)
        page = context.new_page()
        page.goto(self.live_server_url + reverse("correspondence:incoming_create"))
        self.assertShown(page.locator("main form.uas-form"), True, True)
        for name in ("party_entity", "party_name"):
            self.assertTrue(page.locator(f"#incoming_{name}_helptext").is_visible())

    def test_edit_shows_the_field_of_the_saved_type(self):
        self.page.goto(self.live_server_url + reverse("correspondence:entry_detail", args=[self.data.mail[0].pk]), wait_until="networkidle")
        self.page.locator("a[data-editor=wide]").first.click()  # تنقّل معزَّز ثم نافذة
        form = self.page.locator("#uas-editor[open] form")
        form.wait_for()
        self.assertShown(form, False, False)


@FAST_HASHER
class WithdrawFromRowTests(BrowserTestCase):
    def test_row_button_opens_and_closes_its_form(self):
        data = build_demo_dataset()
        page = self.new_page(cookies=[session_cookie(data.users["head1"], self.live_server_url)])
        page.goto(self.live_server_url + reverse("correspondence:entry_detail", args=[data.mail[0].pk]), wait_until="networkidle")
        panel = page.locator("details[id^=withdraw-]")
        button = page.locator("table [data-discloses]")
        self.assertFalse(panel.is_visible())
        self.assertEqual(button.get_attribute("aria-expanded"), "false")
        button.focus()
        page.keyboard.press("Enter")
        self.assertTrue(panel.locator("[name=reason]").is_visible())
        self.assertEqual(page.evaluate("document.activeElement.name"), "reason")
        self.assertEqual(button.get_attribute("aria-expanded"), "true")
        panel.locator("summary").click()
        panel.wait_for(state="hidden")  # حدث toggle غير متزامن
        self.assertTrue(button.evaluate("b => b === document.activeElement"))
        self.assertEqual(button.get_attribute("aria-expanded"), "false")


@FAST_HASHER
class ReferDialogTests(BrowserTestCase):
    """بعد الإحالة من النافذة: صفحة القيد لمن بقيت رؤيته، والسجل لمن كان يراه بالإحالة إليه وحدها."""

    def assertRefers(self, actor, entry, assignee, ends_at):
        page = self.new_page(cookies=[session_cookie(actor, self.live_server_url)])
        page.goto(self.live_server_url + reverse("correspondence:entry_detail", args=[entry.pk]), wait_until="networkidle")
        page.locator(f"a[data-editor][href='{reverse('correspondence:incoming_refer', args=[entry.pk])}']").click()
        form = page.locator("#uas-editor[open] form")
        form.locator("[name=assignee]").select_option(str(assignee.pk))
        form.locator("button[type=submit]").first.click()
        page.locator("#uas-editor[open]").wait_for(state="detached")
        page.wait_for_load_state("networkidle")
        self.assertEqual((page.url, page.locator("h1").inner_text()), (self.live_server_url + ends_at[0], ends_at[1]))
        self.assertTrue(page.locator("[data-toast]", has_text=f"أُحيل الوارد إلى {assignee.full_name}.").is_visible())
        return page

    def test_ends_where_the_actor_can_still_look(self):
        data = build_demo_dataset()
        supervisor, auditor = data.users["sup1"], data.users["aud1"]
        for user in (supervisor, auditor):
            user.division = "it_payment_systems"
            user.save()
        entry = data.mail[0]
        detail = reverse("correspondence:entry_detail", args=[entry.pk]), f"وارد {entry.reference}"
        register = reverse("correspondence:entry_list"), "سجل البريد"
        with self.subTest("الرؤية باقية"):  # من «إحالة»
            page = self.assertRefers(data.users["head1"], entry, supervisor, detail)
            self.assertTrue(page.get_by_text(f"محال إلى: {supervisor.full_name}").is_visible())
        with self.subTest("الرؤية سقطت"):  # من «إعادة الإحالة»
            self.assertRefers(supervisor, entry, auditor, register)


@FAST_HASHER
class ReplyDialogTests(BrowserTestCase):
    """زر «رد» في صفحة الوارد، وتغيير الوارد المردود عليه من صفحة الكتاب."""

    def setUp(self):
        super().setUp()
        self.data = build_demo_dataset()
        self.head, self.supervisor = self.data.users["head1"], self.data.users["sup1"]

    def open(self, user, entry):
        page = self.new_page(cookies=[session_cookie(user, self.live_server_url)])
        page.goto(self.live_server_url + self.detail(entry), wait_until="networkidle")
        return page

    def detail(self, entry):
        return reverse("correspondence:entry_detail", args=[entry.pk])

    def test_reply_dialog_lands_on_the_new_letter(self):
        received = self.data.mail[0]
        page = self.open(self.head, received)
        page.get_by_role("link", name="رد", exact=True).click()
        form = page.locator("#uas-editor[open] form")
        self.assertEqual(form.locator("[name=reply_to]").input_value(), str(received.pk))
        self.assertEqual(form.locator("[name=addressee]").input_value(), received.party_name)
        self.assertTrue(form.locator("[name=closes_transaction]").is_checked())
        form.locator("[name=addressee]").fill("جهة تجريبية")
        form.locator("[name=body]").fill("نص الرد.")
        form.locator("[name=subject]").fill(" ")
        form.locator("button[type=submit]").first.click()  # يرفضه الخادم: يبقى النموذج بما كُتب وباختيار الوارد
        form.locator("[name=subject][aria-invalid=true]").wait_for()
        self.assertEqual(form.locator("[name=reply_to]").input_value(), str(received.pk))
        form.locator("[name=subject]").fill("رد تجريبي")
        form.locator("button[type=submit]").first.click()
        page.locator("#uas-editor[open]").wait_for(state="detached")
        page.wait_for_load_state("networkidle")
        letter = Entry.objects.get(reply_to=received)
        self.assertEqual(page.url, self.live_server_url + self.detail(letter))
        self.assertTrue(page.locator("[data-toast]", has_text="حُفظت مسودة الكتاب").is_visible())
        page.locator(".uas-cards a", has_text=f"وارد {received.reference}").click()
        page.wait_for_url(self.live_server_url + self.detail(received))
        self.assertTrue(page.get_by_role("heading", name="القيود المرتبطة").is_visible())

    def test_top_secret_incoming_is_offered_to_who_may_raise_the_letter(self):
        """من ليس مُعدّ الكتاب ولا مديراً لا يُعرض عليه وارد يرفعه؛ والمدير يربطه فيرتفع."""
        for name in ("sup1", "aud1"):
            self.data.users[name].division = "it_payment_systems"
            self.data.users[name].save()
        received, letter, who = self.data.mail[0], self.data.letters[0], {"actor": self.head, "ip": "127.0.0.1"}
        entries.reclassify(received.pk, "top_secret", received.circulation_scope, **who)
        referrals.refer(received.pk, assignee=self.supervisor, instructions="", due_on=None, seen_referral_id=None, **who)
        for user, offered in ((self.supervisor, 0), (self.head, 1)):
            page = self.open(user, letter)
            page.locator(".uas-menu > summary", has_text="المزيد").click()
            page.locator("summary", has_text="ربط بوارد يرد عليه").click()
            form = page.locator(f"form[action='{reverse('correspondence:entry_reply', args=[letter.pk])}']")
            self.assertTrue(form.locator("[name=reply_to]").is_visible())
            self.assertEqual(form.locator(f"[name=reply_to] option[value='{received.pk}']").count(), offered, user.username)
        form.locator("[name=reply_to]").select_option(str(received.pk))
        form.locator("button[type=submit]").click()
        page.locator("[data-toast]", has_text="حُفظ الوارد الذي يرد عليه الكتاب.").wait_for()
        self.assertEqual(Entry.objects.get(pk=letter.pk).classification, "top_secret")
