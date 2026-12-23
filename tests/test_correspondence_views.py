"""شاشات سجل البريد: القائمة والتفاصيل والوارد والافتتاح والملفات (docs/specs/correspondence.md §9 و§10 و§11)."""
import re
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.db import connection
from django.test import Client, override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import Division
from apps.auditlog.models import AuditEvent
from apps.correspondence import incoming
from apps.correspondence.models import (
    Circulation,
    Classification,
    Entry,
    EntryFile,
    FileRole,
    Issuer,
    PartyType,
    RegisterCounter,
    Status,
)
from apps.correspondence.numbering import today
from tests.base import assert_rows_locked_before_first_event, enable_mfa, make_user
from tests.test_correspondence_files import PNG, TEST_CARD, note, pdf_bytes, upload
from tests.test_correspondence_incoming import IncomingTestCase
from tests.ui.browser.sessions import session_cookie


class PageMixin:
    """طلبات صفحات سجل البريد بجلسة مستخدم تجاوز المصادقة الثنائية."""

    def as_user(self, user, **extra):
        if not user.mfa_enabled:
            enable_mfa(user)
        cookie = session_cookie(user, "http://testserver")
        client = Client(**extra)
        client.cookies[cookie["name"]] = cookie["value"]
        return client

    def get(self, user, name, *args, query=None, **extra):
        return self.as_user(user).get(reverse(f"correspondence:{name}", args=args), query or {}, **extra)

    def post(self, user, name, *args, data=None, follow=False, **extra):
        return self.as_user(user).post(reverse(f"correspondence:{name}", args=args), data or {}, follow=follow, **extra)


class ViewTestCase(PageMixin, IncomingTestCase):
    def listed(self, user, **query):
        return set(self.get(user, "entry_list", query=query).context["page_obj"].object_list)

    def form_data(self, **fields):
        return {
            "party_type": "external",
            "party_name": "جهة خارجية",
            "received_on": today().strftime("%Y/%m/%d"),
            "received_via": "paper",
            "subject": "طلب بيانات",
            "classification": "secret",
            "circulation_scope": "limited_distribution",
            "no_file_reason": "الأصل ورقي في خزانة القسم",
            **fields,
        }


class ListTests(ViewTestCase):
    def test_only_holders_of_view_open_the_register(self):
        for user in (self.viewer, self.sysadmin, self.auditee, make_user("root_v", "viewer", is_superuser=True)):
            with self.subTest(user=user.username):
                self.assertEqual(self.get(user, "entry_list").status_code, 403)
        self.assertEqual(self.get(self.registrar, "entry_list").status_code, 200)

    def test_out_of_scope_is_404_and_absent_from_list_and_count(self):
        hidden = self.register(actor=self.director, subject="قيد غير مرئي")
        mine = self.register(subject="قيد مرئي")
        response = self.get(self.registrar, "entry_list")
        self.assertEqual(list(response.context["page_obj"].object_list), [mine])
        self.assertEqual(response.context["page_obj"].paginator.count, 1)
        self.assertEqual({tab["count"] for tab in response.context["tabs"]}, {0, 1})
        self.assertNotContains(response, "قيد غير مرئي")
        self.assertEqual(self.get(self.registrar, "entry_detail", hidden.pk).status_code, 404)
        self.assertEqual(self.get(self.registrar, "incoming_edit", hidden.pk).status_code, 404)
        self.assertEqual(self.listed(self.registrar, q=hidden.reference), set())
        for name in ("incoming_close", "entry_reopen", "entry_reclassify", "entry_link", "file_upload"):
            with self.subTest(name):
                self.assertEqual(self.post(self.registrar, name, hidden.pk, data={"reason": "س"}).status_code, 404)

    def test_search_accepts_full_reference_and_arabic_digits(self):
        letter = self.outgoing(
            status=Status.APPROVED, year=today().year, number=40, dated_on=today(), subject="كتاب", addressee="المدير المفوض"
        )
        entry = self.register(subject="طلب كشوفات", their_number="ص/991")
        year = today().year
        cases = {
            "٤/١/٤٠": letter,
            "4/1/40": letter,
            " 4 / 1 / 40 ": letter,
            "40": letter,
            "المفوض": letter,
            f"18/{year}": entry,
            f"١٨/{year}": entry,
            "18": entry,
            "كشوفات": entry,
            "جهة خارجية": entry,
            "ص/٩٩١": entry,
        }
        for query, expected in cases.items():
            with self.subTest(query=query):
                self.assertEqual(self.listed(self.director, q=query), {expected})
        long = "9" * 5000  # يتجاوز حد int() في بايثون، وما قبله حدود أعمدة القاعدة
        for query in (
            "4/2/40", "18/2020", "99999999999999999999", "4/9/40", "2147483648", "4/99999/1", "4/1/2147483648",
            "2147483648/2026", "1/9999", long, f"4/1/{long}", f"4/{long}/1", f"{long}/2026", "\x00",
        ):
            with self.subTest(query=query[:30]):
                self.assertEqual(self.listed(self.director, q=query), set())

    def test_list_filters(self):
        numbered = {"year": today().year, "dated_on": today() - timedelta(days=40)}
        approved = self.outgoing(status=Status.APPROVED, number=1, **numbered)
        issued = self.outgoing(status=Status.ISSUED, number=2, issuer=Issuer.IT, **numbered)
        EntryFile.objects.create(
            entry=issued, role=FileRole.SIGNED, file="correspondence/x", original_filename="signed.pdf", content_type="application/pdf",
            size_bytes=1, sha256="0" * 64, uploaded_by=self.director,
        )
        draft = self.outgoing()
        external = self.register()
        bank = self.register(party_type=PartyType.CENTRAL_BANK)
        self.close(bank)
        recent = today().strftime("%Y/%m/%d")
        for query, expected in (
            ({}, {approved, issued, draft, external, bank}),
            ({"direction": "incoming"}, {external, bank}),
            ({"direction": "outgoing"}, {approved, issued, draft}),
            ({"status": "closed"}, {bank}),
            ({"from": recent}, {external, bank}),
            ({"to": (today() - timedelta(days=30)).strftime("%Y/%m/%d")}, {approved, issued}),
            ({"party_type": "central_bank"}, {bank}),
            ({"issuer": "6"}, {issued}),
            ({"awaiting_signed": "1"}, {approved}),
            ({"direction": "incoming", "status": "registered"}, {external}),
            # قيمة غير معروفة تُهمل ولا تسقط الصفحة
            ({"direction": "x", "status": "x", "party_type": "x", "issuer": "x"}, {approved, issued, draft, external, bank}),
        ):
            with self.subTest(**query):
                self.assertEqual(self.listed(self.director, **query), expected)
        response = self.get(self.director, "entry_list", query={"from": "2026/99/99"})
        self.assertContains(response, "قيمة التاريخ في المرشِّح غير صحيحة")

    def test_sorting_and_partial_results(self):
        first, second = self.register(subject="أ"), self.register(subject="ب")
        rows = self.get(self.director, "entry_list", query={"sort": "subject", "dir": "desc"}).context["page_obj"].object_list
        self.assertEqual(list(rows), [second, first])
        partial = self.as_user(self.director).get(reverse("correspondence:entry_list"), HTTP_HX_REQUEST="true")
        self.assertTemplateNotUsed(partial, "layouts/list.html")
        self.assertContains(partial, first.reference)

    def test_queries_do_not_grow_with_rows(self):
        def count():
            client = self.as_user(self.division_head)
            url = reverse("correspondence:entry_list")
            client.get(url)
            with CaptureQueriesContext(connection) as captured:
                client.get(url)
            return len(captured)

        def fill():
            for number in range(3):
                self.register([], actor=self.division_head, no_file_reason="س", engagement=self.engagement,
                              party_type=PartyType.INTERNAL, party_entity=self.entity)

        fill()
        before = count()
        fill()
        self.assertEqual(count(), before)

    def test_ar_and_en_routes(self):
        entry = self.register(party_type=PartyType.CENTRAL_BANK)
        for name, args, arabic, english in (
            ("entry_list", (), "سجل البريد", "Mail register"),
            ("entry_detail", (entry.pk,), "البنك المركزي العراقي", "Central Bank of Iraq"),
            ("incoming_create", (), "تسجيل وارد", "Register incoming mail"),
            ("incoming_edit", (entry.pk,), "تعديل الوارد", "Edit incoming mail"),
        ):
            url = reverse(f"correspondence:{name}", args=args)
            with self.subTest(name):
                self.assertTrue(url.startswith("/correspondence/"))
                self.assertContains(self.as_user(self.registrar).get(url), arabic)
                self.assertContains(self.as_user(self.registrar).get(f"/en{url}"), english)


class UploadsDeadlineTests(ViewTestCase):
    def notice(self, user, until):
        with override_settings(CORRESPONDENCE_UPLOADS_UNTIL=until):
            return self.get(user, "entry_list").context["uploads_notice"]

    def test_directors_are_warned_in_the_last_thirty_days(self):
        for user in (self.director, self.deputy):
            with self.subTest(user=user.username):
                self.assertIsNone(self.notice(user, today() + timedelta(days=31)))
                self.assertIn((today() + timedelta(days=30)).strftime("%Y/%m/%d"), str(self.notice(user, today() + timedelta(days=30))))
                self.assertIsNotNone(self.notice(user, today()))
        self.assertIsNone(self.notice(self.director, date.max))
        self.assertIsNone(self.notice(self.registrar, today()))

    def test_stopped_uploads_are_shown_to_directors(self):
        for until in (None, today() - timedelta(days=1)):
            with self.subTest(until=until):
                self.assertIsNotNone(self.notice(self.director, until))


class OpeningPageTests(ViewTestCase):
    def test_opening_page_shown_to_director_until_first_number(self):
        self.assertContains(self.get(self.director, "entry_list"), reverse("correspondence:opening"))
        for user in (self.deputy, self.division_head, self.registrar):
            with self.subTest(user=user.username):
                self.assertNotContains(self.get(user, "entry_list"), reverse("correspondence:opening"))
                self.assertEqual(self.get(user, "opening").status_code, 403)
                self.assertEqual(self.post(user, "opening", data={"incoming": "5"}).status_code, 403)
        response = self.post(self.director, "opening", data={"incoming": "٢٥", "outgoing": "40"})
        self.assertRedirects(response, reverse("correspondence:entry_list"))
        self.assertEqual(
            dict(RegisterCounter.objects.values_list("direction", "opening_number")), {"incoming": 25, "outgoing": 40}
        )
        self.assertEqual(self.register().number, 26)
        self.outgoing(status=Status.APPROVED, year=today().year, number=41, dated_on=today())
        self.assertNotContains(self.get(self.director, "entry_list"), reverse("correspondence:opening"))
        self.assertContains(self.get(self.director, "opening"), "لا يتغير رقم افتتاحه")
        self.post(self.director, "opening", data={"incoming": "1", "outgoing": "1"})
        self.assertEqual(self.last_number(), 26)

    def test_locked_direction_does_not_block_the_other(self):
        self.register()
        self.post(self.director, "opening", data={"incoming": "3", "outgoing": "7"})
        self.assertEqual(self.last_number(), 18)
        self.assertEqual(RegisterCounter.objects.get(direction="outgoing").opening_number, 7)

    def test_invalid_values_are_refused(self):
        RegisterCounter.objects.all().delete()
        for data in ({"incoming": "-1"}, {"incoming": "1000000"}, {"incoming": "x"}, {}):
            with self.subTest(**data):
                self.assertEqual(self.post(self.director, "opening", data=data).status_code, 200)
        self.assertFalse(RegisterCounter.objects.exists())
        self.post(self.director, "opening", data={"incoming": "0"})
        self.assertEqual(self.last_number(), 0)

    def test_unchanged_value_writes_no_event(self):
        events = self.events("register_opening_set")
        before = events.count()
        self.post(self.director, "opening", data={"incoming": "17", "outgoing": "2"})
        self.assertEqual(events.count(), before + 1)

    @skipUnlessDBFeature("has_select_for_update")
    def test_saving_both_numbers_locks_both_before_the_first_event(self):
        with CaptureQueriesContext(connection) as captured:
            self.post(self.director, "opening", data={"incoming": "20", "outgoing": "7"})
        self.assertEqual(RegisterCounter.objects.get(direction="outgoing").opening_number, 7)
        assert_rows_locked_before_first_event(self, captured)

    def test_registering_waits_for_the_opening_number(self):
        RegisterCounter.objects.all().delete()
        page = self.get(self.registrar, "entry_list")
        self.assertContains(page, "رقم افتتاح")
        self.assertNotContains(page, reverse("correspondence:incoming_create"))
        self.assertRedirects(self.get(self.registrar, "incoming_create"), reverse("correspondence:entry_list"))


class IncomingFormTests(ViewTestCase):
    def test_register_and_show_number(self):
        data = self.form_data(no_file_reason="", files=[upload(), upload("scan.png", PNG, "image/png")], pan_attestation="on")
        response = self.post(self.registrar, "incoming_create", data=data, follow=True)
        entry = Entry.objects.get()
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertContains(response, f"18/{today().year}")
        self.assertEqual(entry.files.count(), 2)
        self.assertContains(response, "لم يُفحص", count=2)

    def test_registering_without_permission_is_refused(self):
        for user in (self.viewer, self.sysadmin, self.auditee):
            with self.subTest(user=user.username):
                self.assertEqual(self.get(user, "incoming_create").status_code, 403)
                self.assertEqual(self.post(user, "incoming_create", data=self.form_data()).status_code, 403)

    def test_rejected_file_keeps_text_and_explains_registering_without_it(self):
        data = self.form_data(no_file_reason="", files=[note(content=TEST_CARD.encode())], pan_attestation="on")
        response = self.post(self.registrar, "incoming_create", data=data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "طلب بيانات")
        self.assertContains(response, "note.txt")
        self.assertContains(response, "سجّل الوارد بلا ملف")
        self.assertFalse(Entry.objects.exists())
        # في النافذة تبقى القيم والملف المختار، فيعود الخطأ وحده
        data["files"] = [note(content=TEST_CARD.encode())]
        dialog = self.post(self.registrar, "incoming_create", data=data, HTTP_X_UAS_EDITOR="1")
        self.assertIn("سجّل الوارد بلا ملف", dialog.json()["error"])

    def test_subject_with_card_number_is_refused(self):
        response = self.post(self.registrar, "incoming_create", data=self.form_data(subject=f"بطاقة {TEST_CARD}"))
        self.assertIn("subject", response.context["form"].errors)
        self.assertFalse(Entry.objects.exists())

    def test_engagement_choices_and_posted_id_follow_scope(self):
        outside = self.make_engagement(Division.FINANCIAL_AUDIT)
        form = self.get(self.member_auditor, "incoming_create").context["form"]
        self.assertEqual(list(form.fields["engagement"].queryset), [self.engagement])
        response = self.post(self.member_auditor, "incoming_create", data=self.form_data(engagement=str(outside.pk)))
        self.assertIn("engagement", response.context["form"].errors)
        self.assertFalse(Entry.objects.exists())

    def test_duplicate_is_a_warning_that_can_be_confirmed(self):
        first = self.register(their_number="77", their_date=today())
        data = self.form_data(their_number="٧٧", their_date=today().strftime("%Y/%m/%d"))
        response = self.post(self.registrar, "incoming_create", data=data)
        self.assertContains(response, first.reference)
        self.assertContains(response, 'name="confirm_duplicate"')
        self.assertEqual(Entry.objects.count(), 1)
        confirmed = {**data, "confirm_duplicate": "on", "confirmed_letter": response.context["form"]["confirmed_letter"].value()}
        self.post(self.registrar, "incoming_create", data=confirmed)
        self.assertEqual(Entry.objects.count(), 2)

    def test_duplicate_confirmation_covers_the_warned_letter_only(self):
        yesterday = today() - timedelta(days=1)
        self.register(their_number="77", their_date=today())
        self.register(their_number="78", their_date=today())
        self.register(their_number="77", their_date=yesterday)
        self.register(their_number="77", their_date=today(), party_name="جهة أخرى")
        data = self.form_data(their_number="77", their_date=today().strftime("%Y/%m/%d"))
        warned = self.post(self.registrar, "incoming_create", data=data).context["form"]
        confirmed = {**data, "confirm_duplicate": "on", "confirmed_letter": warned["confirmed_letter"].value()}
        for change in (
            {"their_number": "78"},
            {"their_date": yesterday.strftime("%Y/%m/%d")},
            {"party_name": "جهة أخرى"},
            {"confirmed_letter": ""},
        ):
            with self.subTest(**change):
                response = self.post(self.registrar, "incoming_create", data={**confirmed, **change})
                self.assertTrue(response.context["duplicates"])
                self.assertFalse(response.context["form"]["confirm_duplicate"].value())
                self.assertEqual(Entry.objects.count(), 4)
        self.post(self.registrar, "incoming_create", data={**confirmed, "subject": "موضوع مصحَّح"})
        self.assertEqual(Entry.objects.count(), 5)

    def test_total_size_of_files_is_capped_and_keeps_the_text(self):
        data = self.form_data(no_file_reason="", files=[upload("a.pdf"), upload("b.pdf")], pan_attestation="on")
        size = data["files"][0].size
        with mock.patch("apps.correspondence.forms.MAX_TOTAL_BYTES", size * 2 - 1):
            response = self.post(self.registrar, "incoming_create", data=data)
            self.assertIn("مجموع الملفات", str(response.context["form"].errors["files"]))
            self.assertContains(response, "طلب بيانات")
            self.assertFalse(Entry.objects.exists())
        self.assertContains(response, "data-max-bytes")
        data["files"] = [upload("a.pdf"), upload("b.pdf")]
        with mock.patch("apps.correspondence.forms.MAX_TOTAL_BYTES", size * 2):
            self.assertEqual(self.post(self.registrar, "incoming_create", data=data).status_code, 302)

    def test_english_errors_use_the_term_of_the_labels(self):
        url = "/en" + reverse("correspondence:incoming_create")
        for fields in ({"party_name": ""}, {"party_type": "internal"}):
            with self.subTest(**fields):
                response = self.as_user(self.registrar).post(url, self.form_data(**fields))
                errors = str(response.context["form"].errors)
                self.assertIn("entity", errors)
                self.assertNotIn(" party", errors)

    def test_duplicate_warning_does_not_reveal_invisible_entry(self):
        self.register(actor=self.director, their_number="77", their_date=today())
        data = self.form_data(their_number="77", their_date=today().strftime("%Y/%m/%d"))
        self.assertEqual(self.post(self.registrar, "incoming_create", data=data).status_code, 302)
        self.assertEqual(Entry.objects.count(), 2)

    def test_edit_form_saves_and_leaves_classification(self):
        entry = self.register()
        form = self.get(self.registrar, "incoming_edit", entry.pk).context["form"]
        for field in ("classification", "circulation_scope", "engagement", "files", "no_file_reason"):
            self.assertNotIn(field, form.fields)
        self.assertEqual(form["subject"].value(), "طلب بيانات")
        response = self.post(self.registrar, "incoming_edit", entry.pk, data=self.form_data(subject="بعد التعديل"))
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        entry.refresh_from_db()
        self.assertEqual((entry.subject, entry.classification), ("بعد التعديل", Classification.SECRET))
        self.close(entry)
        self.assertEqual(self.get(self.registrar, "incoming_edit", entry.pk).status_code, 403)

    def test_edit_without_file_keeps_the_missing_file_reason(self):
        entry = self.register([], no_file_reason="سبب أول")
        self.assertIn("no_file_reason", self.get(self.registrar, "incoming_edit", entry.pk).context["form"].fields)
        response = self.post(self.registrar, "incoming_edit", entry.pk, data=self.form_data(no_file_reason=""))
        self.assertIn("no_file_reason", response.context["form"].errors)


class IncomingFormLayoutTests(ViewTestCase):
    def assertGrouped(self, response):
        """كل حقل ظاهر داخل مجموعة واحدة بعنوان، ولا مجموعة فارغة."""
        html = response.content.decode()
        groups = re.findall(r"<fieldset[^>]*>\s*<legend[^>]*>\s*([^<]+?)\s*</legend>(.*?)</fieldset>", html, re.S)
        self.assertTrue(groups)
        for title, body in groups:
            self.assertIn('class="field"', body, title)
        grouped = [name for _, body in groups for name in re.findall(r'<(?:input|select|textarea)\b[^>]*?\bname="(\w+)"', body)]
        form = response.context["form"]
        self.assertCountEqual(grouped, [f.name for f in form if not f.is_hidden and f.name != "confirm_duplicate"])
        return [title for title, _ in groups]

    def test_fields_are_grouped_under_titles(self):
        titles = self.assertGrouped(self.get(self.registrar, "incoming_create"))
        self.assertEqual(titles, ["الجهة المرسلة", "الكتاب", "الاستلام والربط", "الملفات"])

    def test_groups_follow_the_fields_the_form_has(self):
        with self.settings(CORRESPONDENCE_UPLOADS_UNTIL=None):
            self.assertIn("الملفات", self.assertGrouped(self.get(self.registrar, "incoming_create")))
        with_file = self.register()
        self.assertNotIn("الملفات", self.assertGrouped(self.get(self.registrar, "incoming_edit", with_file.pk)))
        without_file = self.register([], no_file_reason="الأصل في الخزانة")
        self.assertIn("الملفات", self.assertGrouped(self.get(self.registrar, "incoming_edit", without_file.pk)))

    def test_duplicate_confirmation_is_a_titled_group_beside_the_warning(self):
        self.register(their_number="77", their_date=today())
        data = self.form_data(their_number="77", their_date=today().strftime("%Y/%m/%d"))
        html = self.post(self.registrar, "incoming_create", data=data).content.decode()
        group = html.split("<fieldset")[1].split("</fieldset>")[0]  # أول مجموعة، تحت التحذير مباشرة
        self.assertIn("<legend>", group)
        self.assertIn('name="confirm_duplicate"', group)
        self.assertEqual(html.count('name="confirm_duplicate"'), 1)
        self.assertEqual(html.count('name="confirmed_letter"'), 1)

    def test_subject_is_one_line_whatever_was_typed(self):
        self.post(self.registrar, "incoming_create", data=self.form_data(subject="طلب بيانات\r\n\r\nالربع الثاني\nللسنة"))
        self.assertEqual(Entry.objects.get().subject, "طلب بيانات الربع الثاني للسنة")

    def test_text_of_the_other_party_type_is_ignored_without_error(self):
        """الحقل المخفي يُرسل بنصه، فلا يُنتج خطأً لا يراه المستخدم ولا يصل إلى القيد."""
        response = self.post(
            self.registrar, "incoming_create", data=self.form_data(party_type="central_bank", party_name="نص باقٍ من اختيار سابق")
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Entry.objects.get().party_name, "البنك المركزي العراقي")


class DetailLayoutTests(ViewTestCase):
    def page(self, user, entry):
        response = self.get(user, "entry_detail", entry.pk)
        return response, response.content.decode()

    def test_every_allowed_action_is_reachable_and_no_other(self):
        names = {"close": "incoming_close", "reopen": "entry_reopen", "reclassify": "entry_reclassify", "link": "entry_link", "add_file": "file_upload"}
        for user in (self.director, self.division_head, self.member_auditor):
            for closed in (False, True):
                entry = self.register(actor=self.member_auditor, engagement=self.engagement)
                if closed:
                    self.close(entry)
                response, html = self.page(user, entry)
                for action, name in names.items():
                    with self.subTest(user=user.username, closed=closed, action=action):
                        self.assertEqual(f'action="{reverse(f"correspondence:{name}", args=[entry.pk])}"' in html, response.context["can"][action])

    def test_header_keeps_one_primary_and_secondary_actions_under_more(self):
        entry = self.register(actor=self.director, engagement=self.engagement)
        _, html = self.page(self.director, entry)
        head = html.split('class="uas-head__actions"')[1].split('class="uas-meta"')[0]
        self.assertEqual(len(re.findall(r'<(?:summary|a)\b[^>]*data-variant="primary"', head)), 1)
        self.assertLess(head.index("إغلاق الوارد"), head.index(">تعديل<"))
        more = head.split("المزيد")[1]
        for name in ("entry_link", "entry_reclassify"):
            self.assertIn(reverse(f"correspondence:{name}", args=[entry.pk]), more)
        self.assertNotIn("المزيد", self.page(self.member_auditor, self.close(entry))[1].split('class="uas-head__actions"')[1].split('class="uas-meta"')[0])

    def test_withdraw_is_a_row_action_that_opens_a_form_outside_the_table(self):
        entry = self.register([upload("a.pdf", pdf_bytes()), upload("b.png", PNG, "image/png")])
        _, html = self.page(self.registrar, entry)
        table = html.split("<table")[1].split("</table>")[0]
        self.assertNotIn("<form", table)
        for row in entry.files.all():
            with self.subTest(row.original_filename):
                self.assertIn(f'href="#withdraw-{row.pk}"', table)
                panel = html.split(f'id="withdraw-{row.pk}"')[1].split("</details>")[0]
                self.assertIn(reverse("correspondence:file_withdraw", args=[row.pk]), panel)
                self.assertIn('name="reason"', panel)

    def test_file_forms_name_the_opener_and_the_submit_differently(self):
        entry = self.register()
        _, html = self.page(self.registrar, entry)
        for panel_id in ("upload-file", f"withdraw-{entry.files.get().pk}"):
            with self.subTest(panel_id):
                panel = html.split(f'id="{panel_id}"')[1].split("</details>")[0]
                opener = re.sub(r"<[^>]+>", "", panel.split("<summary")[1].split(">", 1)[1].split("</summary>")[0]).strip()
                submit = re.search(r'<button type="submit"[^>]*>([^<]+)</button>', panel).group(1).strip()
                self.assertFalse(opener.startswith(submit), (opener, submit))
        self.assertLess(html.index('id="withdraw-'), html.index('id="upload-file"'))

    def test_actions_bar_exists_only_with_an_action(self):
        entry = self.register(actor=self.director, engagement=self.engagement)
        for user, shown in ((self.director, True), (self.member_auditor, False)):
            with self.subTest(user.username):
                response, html = self.page(user, entry)
                self.assertEqual(response.status_code, 200)
                self.assertEqual("uas-disclose" in html, shown)

    def test_party_type_is_not_repeated_when_it_names_the_party(self):
        for party_type, shown in (("central_bank", False), ("abbas_shrine", False), ("external", True)):
            with self.subTest(party_type):
                entry = self.register(party_type=party_type, party_name="جهة خارجية" if shown else "")
                self.assertEqual("نوع الجهة</dt>" in self.page(self.registrar, entry)[1], shown)


class DetailActionTests(ViewTestCase):
    def test_shown_actions_are_what_the_server_accepts(self):
        """كل إجراء ظاهر يقبله الخادم، وكل مخفي يرفضه، لكل من يرى القيد وفي كل حالة."""
        requests = {
            "close": ("incoming_close", {"preset": "keep"}),
            "reopen": ("entry_reopen", {"reason": "سبب"}),
            "reclassify": ("entry_reclassify", {"classification": "top_secret", "circulation_scope": "limited_distribution"}),
            "link": ("entry_link", {"engagement": str(self.engagement.pk)}),
            "add_file": ("file_upload", {"pan_attestation": "on"}),
            "edit": ("incoming_edit", self.form_data(subject="بعد التعديل")),
        }
        for state in ("registered", "closed", "reopened"):
            for user in (self.director, self.division_head, self.member_auditor):
                for action, (name, data) in requests.items():
                    entry = self.register(actor=self.member_auditor, engagement=None if action == "link" else self.engagement)
                    if action == "link" and user == self.division_head:
                        entry = self.register(actor=user)
                    if state != "registered":
                        self.close(entry)
                    if state == "reopened":
                        self.call("reopen", entry, "سبب", actor=self.director)
                    if not self.get(user, "entry_detail", entry.pk).status_code == 200:
                        continue
                    with self.subTest(state=state, user=user.username, action=action):
                        shown = self.get(user, "entry_detail", entry.pk).context["can"][action]
                        payload = {**data, **({"file": note()} if action == "add_file" else {})}
                        before = AuditEvent.objects.count()
                        response = self.post(user, name, entry.pk, data=payload)
                        done = response.status_code == 302 and AuditEvent.objects.count() > before
                        if action == "close" and state == "closed" or action == "reopen" and state != "closed":
                            self.assertFalse(shown)
                        self.assertEqual(shown, done)

    def test_close_needs_a_reason_and_offers_filing(self):
        entry = self.register(actor=self.division_head)
        self.post(self.division_head, "incoming_close", entry.pk, data={"preset": "", "reason": " "})
        entry.refresh_from_db()
        self.assertEqual(entry.status, Status.REGISTERED)
        self.post(self.division_head, "incoming_close", entry.pk, data={"preset": "keep", "reason": ""})
        entry.refresh_from_db()
        self.assertEqual((entry.status, entry.close_reason), (Status.CLOSED, "للحفظ والعلم"))

    def test_close_keeps_written_reason(self):
        entry = self.register()
        self.post(self.director, "incoming_close", entry.pk, data={"preset": "keep", "reason": "نسخة للعلم"})
        entry.refresh_from_db()
        self.assertEqual(entry.close_reason, "للحفظ والعلم: نسخة للعلم")

    def test_registrar_is_offered_no_lower_classification(self):
        entry = self.register()
        form = self.get(self.registrar, "entry_detail", entry.pk).context["reclassify_form"]
        self.assertEqual([value for value, _ in form.fields["classification"].choices], ["secret", "top_secret"])
        response = self.post(
            self.registrar, "entry_reclassify", entry.pk, data={"classification": "public", "circulation_scope": "public"}
        )
        self.assertEqual(response.status_code, 403)

    def test_registrar_returns_to_the_entry_after_raising_it_to_top_secret(self):
        entry = self.register()
        response = self.post(
            self.registrar,
            "entry_reclassify",
            entry.pk,
            data={"classification": "top_secret", "circulation_scope": "limited_distribution"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        entry.refresh_from_db()
        self.assertEqual(entry.classification, "top_secret")

    def test_unlink_by_director(self):
        entry = self.register(actor=self.member_auditor, engagement=self.engagement)
        self.post(self.director, "entry_link", entry.pk, data={"engagement": ""})
        entry.refresh_from_db()
        self.assertIsNone(entry.engagement)

    def test_top_secret_title_and_breadcrumb_reveal_nothing(self):
        entry = self.register(classification=Classification.TOP_SECRET, subject="موضوع حساس", party_name="جهة حساسة")
        html = self.get(self.registrar, "entry_detail", entry.pk).content.decode()
        head = html.split("</head>")[0] + html.split('id="uas-crumbs"')[1].split("</nav>")[0] + html.split("<h1>")[1].split("</h1>")[0]
        self.assertNotIn("حساس", head)

    def test_actions_are_post_only_and_malformed_ids_are_404(self):
        entry = self.register()
        for name in ("incoming_close", "entry_reopen", "entry_reclassify", "entry_link", "file_upload"):
            with self.subTest(name):
                self.assertEqual(self.get(self.director, name, entry.pk).status_code, 405)
        self.assertEqual(self.as_user(self.director).get("/correspondence/not-a-uuid/").status_code, 404)

    def test_timeline_lists_actions_without_reads(self):
        entry = self.register()
        row = entry.files.get()
        self.get(self.registrar, "file_download", row.pk)
        labels = [str(item["label"]) for item in self.get(self.registrar, "entry_detail", entry.pk).context["timeline"]]
        self.assertIn("تسجيل بريد وارد", labels)
        self.assertIn("رفع ملف إلى سجل البريد", labels)
        self.assertNotIn("تنزيل ملف من سجل البريد", labels)


class FileViewTests(ViewTestCase):
    def setUp(self):
        super().setUp()
        self.content = pdf_bytes()
        self.owned = self.register([upload("letter.pdf", self.content), upload("scan.png", PNG, "image/png")])
        self.row = self.owned.files.get(original_filename="letter.pdf")

    def alter(self, content=b"%PDF-altered"):
        Path(self.media, self.row.file.name).write_bytes(content)

    def body(self, response):
        return b"".join(response.streaming_content) if response.streaming else response.content

    def test_out_of_scope_download_and_preview_are_404(self):
        for user in (self.division_head, self.other_head, self.member_auditor):
            for name in ("file_download", "file_preview"):
                with self.subTest(user=user.username, name=name):
                    self.assertEqual(self.get(user, name, self.row.pk).status_code, 404)
        self.assertEqual(self.post(self.other_head, "file_withdraw", self.row.pk, data={"reason": "س"}).status_code, 404)
        self.assertEqual(self.get(self.viewer, "file_download", self.row.pk).status_code, 403)

    def test_view_and_download_are_audited(self):
        for name, code in (("file_preview", "correspondence_file_previewed"), ("file_download", "correspondence_file_downloaded")):
            with self.subTest(name):
                self.assertEqual(self.get(self.registrar, name, self.row.pk).status_code, 200)
                event = self.events(code).get()
                self.assertEqual((event.actor, event.object_id), (self.registrar, str(self.row.pk)))
                self.assertEqual(event.detail["sha256"], self.row.sha256)

    def test_failed_audit_blocks_the_file(self):
        with mock.patch("apps.correspondence.files.record", side_effect=RuntimeError("audit")):
            for name in ("file_preview", "file_download"):
                with self.subTest(name), self.assertRaises(RuntimeError):
                    self.get(self.registrar, name, self.row.pk)

    def test_preview_and_download_serve_the_verified_bytes(self):
        """يُقرأ القرص مرة واحدة: تبديل الملف بعد التحقق لا يصل إلى المستخدم."""
        real = incoming.files.read_verified

        def swap_after_check(entry_file):
            content = real(entry_file)
            self.alter()
            return content

        original = Path(self.media, self.row.file.name).read_bytes()
        for name in ("file_preview", "file_download"):
            Path(self.media, self.row.file.name).write_bytes(original)
            with self.subTest(name), mock.patch("apps.correspondence.files.read_verified", side_effect=swap_after_check):
                response = self.get(self.registrar, name, self.row.pk)
                self.assertEqual(self.body(response), self.content)
                self.assertEqual(response["Content-Type"], "application/pdf")
                self.assertEqual(response["X-Content-Type-Options"], "nosniff")
                self.assertIn("no-store", response["Cache-Control"])

    def test_missing_or_altered_file_shows_message(self):
        detail = reverse("correspondence:entry_detail", args=[self.owned.pk])
        for reason, damage in (("sha256_mismatch", self.alter), ("file_missing", lambda: Path(self.media, self.row.file.name).unlink())):
            damage()
            for name in ("file_preview", "file_download"):
                with self.subTest(reason=reason, name=name):
                    client = self.as_user(self.registrar)
                    response = client.get(reverse(f"correspondence:{name}", args=[self.row.pk]), follow=True)
                    self.assertRedirects(response, detail)
                    self.assertContains(response, "تعذر فتح الملف")
                    event = self.events("correspondence_file_integrity_failed").first()
                    self.assertEqual(event.detail["reason"], reason)
        self.assertEqual(self.events("correspondence_file_integrity_failed").count(), 4)
        self.assertFalse(self.events("correspondence_file_downloaded").exists())

    def test_damaged_file_shows_message_inside_preview_frame(self):
        """المعاينة تُحمَّل في إطار، وصفحة القيد لا تُعرض داخله؛ فتظهر الرسالة في الإطار نفسه."""
        self.alter()
        response = self.get(self.registrar, "file_preview", self.row.pk, HTTP_SEC_FETCH_DEST="iframe")
        self.assertEqual(response.status_code, 409)
        self.assertIn("تعذر فتح الملف", response.content.decode())
        self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")

    def test_unsupported_preview_is_415_without_event(self):
        with mock.patch("apps.correspondence.views.preview_kind", return_value=""):
            self.assertEqual(self.get(self.registrar, "file_preview", self.row.pk).status_code, 415)
        self.assertFalse(self.events("correspondence_file_previewed").exists())

    def test_withdrawn_file_is_seen_by_directors_only(self):
        self.post(self.registrar, "file_withdraw", self.row.pk, data={"reason": "رُفع بالخطأ"})
        self.assertNotContains(self.get(self.registrar, "entry_detail", self.owned.pk), "letter.pdf")
        self.assertEqual(self.get(self.registrar, "file_download", self.row.pk).status_code, 404)
        self.assertContains(self.get(self.deputy, "entry_detail", self.owned.pk), "letter.pdf")
        self.assertContains(self.get(self.deputy, "entry_detail", self.owned.pk), "رُفع بالخطأ")
        self.assertEqual(self.get(self.deputy, "file_download", self.row.pk).status_code, 200)

    def test_withdrawing_the_last_file_asks_for_reason(self):
        other = self.owned.files.exclude(pk=self.row.pk).get()
        self.post(self.registrar, "file_withdraw", other.pk, data={"reason": "رُفع بالخطأ"})
        self.assertContains(self.get(self.registrar, "entry_detail", self.owned.pk), 'name="no_file_reason"')
        response = self.post(self.registrar, "file_withdraw", self.row.pk, data={"reason": "رُفع بالخطأ"}, follow=True)
        self.assertContains(response, "آخر ملف")
        self.post(self.registrar, "file_withdraw", self.row.pk, data={"reason": "خطأ", "no_file_reason": "الأصل ورقي"})
        self.assertContains(self.get(self.registrar, "entry_detail", self.owned.pk), "الأصل ورقي")

    def test_rejected_upload_says_why(self):
        response = self.post(
            self.registrar, "file_upload", self.owned.pk, data={"file": upload("bad.exe", b"MZ"), "pan_attestation": "on"}, follow=True
        )
        self.assertContains(response, "نوع الملف غير مسموح")
        response = self.post(self.registrar, "file_upload", self.owned.pk, data={"file": note()}, follow=True)
        self.assertEqual(EntryFile.objects.count(), 2)

    def test_top_secret_events_hide_the_file_name(self):
        self.call("reclassify", self.owned, Classification.TOP_SECRET, Circulation.LIMITED)
        self.get(self.registrar, "file_download", self.row.pk)
        self.alter()
        self.get(self.registrar, "file_download", self.row.pk)
        for code in ("correspondence_file_downloaded", "correspondence_file_integrity_failed"):
            with self.subTest(code):
                detail = self.events(code).get().detail
                self.assertNotIn("original_filename", detail)
        self.assertEqual(self.events("correspondence_file_integrity_failed").get().detail["reason"], "sha256_mismatch")


class NavigationTests(ViewTestCase):
    def test_item_needs_the_real_permission_even_for_superusers(self):
        from apps.core.navigation import nav_for

        def shown(user):
            return "correspondence" in {item.key for group in nav_for(user) for item in group["items"]}

        root = make_user("root_s", "sysadmin", is_superuser=True)
        root_head = make_user("root_h", "head", is_superuser=True)
        self.assertTrue(all(shown(user) for user in (self.director, self.division_head, self.registrar, root_head)))
        self.assertFalse(any(shown(user) for user in (self.viewer, self.sysadmin, self.auditee, root)))
