"""كشف السجل PDF: ما يدخله، وترتيبه، وشكله، وحدث توليده (docs/specs/correspondence.md §13).

النص والمواضع تُقرأ من صفحات WeasyPrint بعد تخطيطها، كما في اختبارات الكتاب. وبقية الاختبارات من HTML الذي يُولَّد منه الملف.
"""
import io
import re
from datetime import date, timedelta
from html import unescape
from unittest import mock, skipUnless
from urllib.parse import parse_qs, urlsplit

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation
from pypdf import PdfReader

from apps.accounts.models import Division, User
from apps.auditlog.models import AuditEvent
from apps.correspondence import register_pdf
from apps.correspondence.letters import LetterPdfError
from apps.correspondence.models import Classification, Direction, Entry, EntryFile, Issuer, PartyType, Status
from apps.correspondence.register_pdf import BOTH, render_register_pdf
from apps.reports import pdf as pdf_service
from tests.test_correspondence_access import AccessTestCase
from tests.test_correspondence_files import MediaTestCase
from tests.test_correspondence_letter_pdf import DEPARTMENT, HOSTILE
from tests.test_correspondence_views import PageMixin
from tests.test_report_template_v2 import UNCOVERED, lay_out, visual_lines

FIRST, LAST = date(2026, 3, 1), date(2026, 3, 31)
INSIDE = date(2026, 3, 15)
EMPTY = "لا قيود في هذه الفترة"
HTML_TO_PDF = "apps.reports.pdf.html_to_pdf"
BOTTOM = 30  # هامش الصفحة السفلي بالمليمتر، وفيه رقمها
COLUMNS = [(13 + left) * 96 / 25.4 for left in (0, 19, 43, 98, 140, 163)]  # بداية كل عمود، لا يغيّرها طول النص
ISOLATES = str.maketrans("", "", "\u200e\u2060\u2066\u2069")
PERIOD = {"direction": BOTH, "date_from": "2026/03/01", "date_to": "2026/03/31"}


def cells(html):
    """صفوف الكشف: [العدد، التاريخ، الجهة، الموضوع، المهمة، الحالة] لكل قيد."""
    rows = re.findall(r'<tr class="entry">(.*?)</tr>', html, re.S)
    return [
        [unescape(re.sub(r"<[^>]*>", "", cell)).translate(ISOLATES).strip() for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        for row in rows
    ]


class RegisterPdfTestCase(PageMixin, AccessTestCase):
    """قيود مرقّمة تُكتب صفوفاً وحدها؛ والمهمة في شعبة IT وعضوها `member_auditor`."""

    def numbered(self, direction=Direction.OUTGOING, on=INSIDE, **fields):
        defaults = {"year": on.year, "number": next(self.numbers), "dated_on": on, **fields}
        if direction == Direction.INCOMING:
            return self.incoming(**{"party_type": PartyType.EXTERNAL, "party_name": "جهة خارجية", **defaults})
        return self.outgoing(**{"status": Status.ISSUED, "addressee": "فروع الشركة", **defaults})

    def html(self, user=None, direction=BOTH, date_from=FIRST, date_to=LAST):
        """(HTML الكشف، العدد الذي أعاده) لمستخدم من القاعدة كما في كل طلب."""
        with mock.patch(HTML_TO_PDF, side_effect=lambda html: html.encode()):
            content, count = render_register_pdf(
                User.objects.get(pk=(user or self.director).pk), direction=direction, date_from=date_from, date_to=date_to
            )
        return content.decode(), count

    def listed(self, *args, **kwargs):
        html, count = self.html(*args, **kwargs)
        rows = cells(html)
        self.assertEqual(count, len(rows))
        self.assertIn(f"عدد القيود: {count}", re.sub(r"<[^>]*>", "", html).translate(ISOLATES))
        return [row[0] for row in rows]

    def export(self, user=None, client=None, **data):
        client = client or self.as_user(user or self.director)
        return client.post(reverse("correspondence:register_form"), {**PERIOD, **data})

    def faked(self, **options):
        return mock.patch(HTML_TO_PDF, **{"return_value": b"%PDF-1.7 fake", **options})

    def events(self):
        return AuditEvent.objects.filter(event_code="register_exported")


class RegisterScopeTests(RegisterPdfTestCase):
    def test_only_visible_entries(self):
        """خارج النطاق لا يدخل (6)، و«سري للغاية» لا يراه مسؤول شعبة مهمته ولا فريقها ويراه المُحال إليه (9)."""
        secret = self.numbered(engagement=self.engagement)
        top = self.numbered(engagement=self.engagement, classification=Classification.TOP_SECRET, subject="موضوع محجوب")
        own = self.numbered(Direction.INCOMING, created_by=self.other_auditor, classification=Classification.TOP_SECRET)
        for user, expected in (
            (self.director, [secret, top, own]),
            (self.deputy, [secret, top, own]),
            (self.division_head, [secret]),
            (self.member_auditor, [secret]),
            (self.other_auditor, [own]),
            (self.other_head, []),
        ):
            with self.subTest(user=user.username):
                self.assertEqual(self.listed(user), [entry.reference for entry in expected])
                self.assertEqual("موضوع محجوب" in self.html(user)[0], top in expected)

    def test_viewer_without_the_register_gets_nothing(self):
        self.numbered()
        for user in (self.viewer, self.sysadmin, self.auditee):
            self.assertEqual(self.listed(user), [])

    def test_engagement_out_of_scope_is_a_dash(self):
        """قيد أعدّه من لا يرى مهمته: يظهر القيد، ولا يظهر رقم المهمة ولا أنها موجودة."""
        self.numbered(engagement=self.engagement, created_by=self.preparer)
        self.numbered(created_by=self.preparer)
        number = self.engagement.engagement_number
        self.assertEqual([row[4] for row in cells(self.html(self.preparer)[0])], ["—", "—"])
        self.assertNotIn(number, self.html(self.preparer)[0])
        self.assertEqual([row[4] for row in cells(self.html(self.director)[0])], [number, "—"])

    def test_period_is_inclusive_and_validated(self):
        day = timedelta(days=1)
        inside = [self.numbered(on=on) for on in (FIRST, INSIDE, LAST)]
        for on in (FIRST - day, LAST + day):
            self.numbered(on=on)
        self.assertEqual(self.listed(), [entry.reference for entry in inside])
        self.assertEqual(self.listed(date_from=INSIDE, date_to=INSIDE), [inside[1].reference])

        with self.faked() as render:
            for fields, wrong, message in (
                ({"date_from": ""}, "date_from", "مطلوب"),
                ({"date_to": ""}, "date_to", "مطلوب"),
                ({"date_from": "2026/13/45"}, "date_from", "تاريخ"),
                ({"date_to": "\x00غداً"}, "date_to", "تاريخ"),
                ({"date_from": "2026/04/01"}, "date_to", "نهاية الفترة قبل بدايتها"),
                ({"direction": "sideways"}, "direction", ""),
                ({"direction": ""}, "direction", "مطلوب"),
            ):
                with self.subTest(fields=fields):
                    response = self.export(**fields)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(list(response.context["form"].errors), [wrong])
                    self.assertIn(message, " ".join(response.context["form"].errors[wrong]))
                    self.assertContains(response, f'id="register_{wrong}_error"')
            english = self.as_user(self.director).post("/en/correspondence/register/", {**PERIOD, "date_from": "2026/04/01"})
            self.assertContains(english, "The period end is before its start.")
        render.assert_not_called()
        self.assertFalse(self.events().exists())

    def test_direction_filter_and_order(self):
        """جدول لكل اتجاه بعنوانه، بالسنة ثم الرقم لا بترتيب التسجيل."""
        late = self.numbered(on=date(2026, 2, 1), number=5)
        early = self.numbered(on=date(2026, 2, 2), number=2)
        old = self.numbered(on=date(2025, 12, 30), number=9)
        received = self.numbered(Direction.INCOMING, on=date(2026, 1, 5), number=1)
        period = {"date_from": date(2025, 1, 1), "date_to": LAST}
        outgoing = [entry.reference for entry in (old, early, late)]
        self.assertEqual(self.listed(**period), [*outgoing, received.reference])
        self.assertEqual(self.listed(direction=Direction.OUTGOING, **period), outgoing)
        self.assertEqual(self.listed(direction=Direction.INCOMING, **period), [received.reference])
        for direction, titles in ((BOTH, ["البريد الصادر", "البريد الوارد"]), ("outgoing", ["البريد الصادر"]), ("incoming", ["البريد الوارد"])):
            html = self.html(direction=direction, **period)[0]
            self.assertEqual(re.findall(r'<th class="register"[^>]*>([^<]*)</th>', html), titles)

    def test_archived_and_cancelled_included_drafts_not(self):
        on = date(2024, 6, 1)
        archived = self.numbered(Direction.INCOMING, on=on, status=Status.CLOSED)
        cancelled = self.numbered(on=on, status=Status.CANCELLED, addressee="جهة الكتاب الملغى")
        self.outgoing(subject="مسودة بلا رقم")
        self.outgoing(subject="كتاب ينتظر الاعتماد", status=Status.PENDING)
        rows = cells(self.html(date_from=on, date_to=LAST)[0])
        self.assertEqual(rows, [
            [cancelled.reference, "2024/06/01", "جهة الكتاب الملغى", "موضوع", "—", "ملغى"],
            [archived.reference, "2024/06/01", "جهة خارجية", "موضوع", "—", "مغلق"],
        ])

    def test_empty_period(self):
        html, count = self.html()
        self.assertEqual((count, cells(html)), (0, []))
        self.assertEqual(html.count(EMPTY), 2)
        self.numbered(Direction.INCOMING)
        self.assertEqual(self.html()[0].count(EMPTY), 1)
        with self.faked():
            response = self.export(date_from="2020/01/01", date_to="2020/01/01")
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.7 fake")
        self.assertEqual(self.events().get().detail["rows"], 0)

    def test_too_many_refused(self):
        """الحد مما يراه المستخدم وحده: ما حُجب عنه لا يُعدّ ولا يُذكر."""
        for _number in range(3):
            self.numbered(engagement=self.engagement)
        self.numbered(engagement=self.engagement, classification=Classification.TOP_SECRET)
        with mock.patch.object(register_pdf, "MAX_ROWS", 3):
            self.assertEqual(len(self.listed(self.division_head)), 3)
            with self.assertRaisesMessage(ValidationError, "أكثر من 3 قيد"):
                self.html(self.director)
            with self.faked() as render:
                self.assertContains(self.export(), "ضيّق الفترة أو اختر اتجاهاً واحداً")
                english = self.as_user(self.director).post("/en/correspondence/register/", PERIOD)
                self.assertContains(english, "Shorten the period or choose one direction")
            render.assert_not_called()
        self.assertFalse(self.events().exists())
        self.assertEqual(register_pdf.MAX_ROWS, 2000)

    def test_query_count_is_constant(self):
        def queries():
            user = User.objects.select_related("role").get(pk=self.division_head.pk)
            with mock.patch(HTML_TO_PDF, return_value=b""), CaptureQueriesContext(connection) as captured:
                render_register_pdf(user, direction=BOTH, date_from=FIRST, date_to=LAST)
            return [query["sql"] for query in captured]

        def fill():
            engagement = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)
            self.numbered(engagement=engagement)
            self.numbered(Direction.INCOMING, engagement=engagement, party_type=PartyType.INTERNAL, party_entity=self.entity, party_name="جهة")
            self.numbered(Direction.INCOMING, engagement=self.engagement, party_type=PartyType.CENTRAL_BANK)

        fill()
        few = queries()
        for _round in range(5):
            fill()
        many = queries()
        self.assertEqual(len(many), len(few), "\n".join(many))
        self.assertEqual(sum('FROM "correspondence_entry"' in sql for sql in many), 1)


class RegisterRequestTests(RegisterPdfTestCase, MediaTestCase):
    def test_download_is_recorded_and_never_cached(self):
        self.numbered(classification=Classification.TOP_SECRET, subject="موضوع محجوب")
        self.numbered(Direction.INCOMING)
        with self.faked():
            response = self.export(self.deputy)
        self.assertEqual((response.status_code, response["Content-Type"]), (200, "application/pdf"))
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn('filename="register-2026-03-01-2026-03-31.pdf"', response["Content-Disposition"])
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.7 fake")
        event = self.events().get()
        self.assertEqual((event.username_snapshot, event.object_type), ("deputy", "Register"))
        self.assertEqual(event.detail, {"direction": BOTH, "date_from": "2026-03-01", "date_to": "2026-03-31", "rows": 2})

    def test_audit_failure_gives_no_file(self):
        self.numbered()
        client = self.as_user(self.director)
        client.raise_request_exception = False
        with self.faked(), mock.patch("apps.correspondence.views.record", side_effect=RuntimeError("audit")) as record:
            response = self.export(client=client)
        record.assert_called_once()
        self.assertEqual(response.status_code, 500)
        self.assertNotIn(b"%PDF", response.content)
        self.assertFalse(self.events().exists())

    def test_generation_failure_gives_no_event(self):
        self.numbered()
        with self.faked(side_effect=RuntimeError("pdf")), self.assertLogs("apps.correspondence.register_pdf", "ERROR"):
            response = self.export()
        self.assertRedirects(response, reverse("correspondence:entry_list"))
        with self.faked(side_effect=RuntimeError("pdf")), self.assertLogs("apps.correspondence.register_pdf", "ERROR"):
            with self.assertRaises(LetterPdfError):
                render_register_pdf(self.director, direction=BOTH, date_from=FIRST, date_to=LAST)
            client = self.as_user(self.director, HTTP_X_UAS_EDITOR="1")
            self.assertIn("تعذر توليد ملف الكشف", self.export(client=client).json()["error"])
        self.assertFalse(self.events().exists())

    def test_nothing_stored(self):
        self.numbered()
        before = (Entry.objects.count(), EntryFile.objects.count(), self.stored())
        with self.faked():
            self.export()
        self.assertEqual((Entry.objects.count(), EntryFile.objects.count(), self.stored()), before)

    def test_get_never_generates_and_others_are_refused(self):
        """GET يفتح النموذج وحده ولو حمل حقوله؛ ومن لا يفتح السجل يُرفض كما تُرفض شاشته (403)."""
        with self.faked() as render:
            for prefix in ("", "/en"):
                response = self.as_user(self.director).get(prefix + "/correspondence/register/", PERIOD)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response["Content-Type"].startswith("text/html"))
            for user in (self.viewer, self.sysadmin, self.auditee):
                with self.subTest(user=user.username):
                    self.assertEqual(self.get(user, "entry_list").status_code, 403)
                    self.assertEqual(self.export(user).status_code, 403)
                    self.assertEqual(self.get(user, "register_form").status_code, 403)
        render.assert_not_called()
        self.assertFalse(self.events().exists())

    def test_address_after_an_error_opens_the_form(self):
        """بعد خطأ خارج النافذة: فتح العنوان نفسه أو تبديل اللغة يفتح النموذج، لا صفحة فارغة."""
        client = self.as_user(self.director)
        for prefix, other in (("", "/en"), ("/en", "")):
            url = prefix + "/correspondence/register/"
            page = client.post(url, {**PERIOD, "date_to": ""})
            self.assertContains(page, 'id="register_date_to_error"')
            self.assertNotIn("/register/pdf/", page.content.decode())
            switched = other + "/correspondence/register/"
            self.assertContains(page, f'href="{switched}"')
            for target in (url, switched):
                with self.subTest(target=target):
                    self.assertContains(client.get(target), 'id="register_date_to"')

    def test_expired_session_returns_to_the_form(self):
        """انتهت الجلسة عند الإرسال: عنوان العودة بعد الدخول يفتح النموذج."""
        for prefix in ("", "/en"):
            with self.subTest(prefix=prefix), self.faked() as render:
                response = self.client_class().post(prefix + "/correspondence/register/", PERIOD)
                self.assertEqual(response.status_code, 302)
                back = parse_qs(urlsplit(response["Location"]).query)["next"][0]
                self.assertEqual(back, prefix + "/correspondence/register/")
                self.assertContains(self.as_user(self.director).get(back), 'id="register_date_to"')
            render.assert_not_called()
        self.assertFalse(self.events().exists())

    def test_button_and_form(self):
        url = reverse("correspondence:register_form")
        for user in (self.director, self.division_head, self.member_auditor):
            self.assertContains(self.get(user, "entry_list"), f'href="{url}"')
            self.assertEqual(self.get(user, "register_form").status_code, 200)
        page = self.as_user(self.director, HTTP_X_UAS_EDITOR="1").get(url).content.decode()
        self.assertIn(f'action="{url}"', page)
        self.assertEqual(page.count(" action="), 1)
        self.assertContains(self.as_user(self.director).get("/en/correspondence/register/"), "Register listing")

    def test_event_is_readable_in_the_audit_log(self):
        with self.faked():
            self.export()
        page = self.as_user(self.director).get(reverse("auditlog:detail", args=[self.events().get().pk]))
        self.assertContains(page, "توليد كشف بسجل البريد")
        self.assertContains(page, "2026-03-01")


@skipUnless(pdf_service.weasyprint_available(), "WeasyPrint (pango) unavailable")
class RegisterLayoutTests(RegisterPdfTestCase):
    def pages(self, *args, **kwargs):
        return lay_out(self.html(*args, **kwargs)[0], fixed=True)

    def bulk(self, count, **fields):
        Entry.objects.bulk_create([
            Entry(**{
                "direction": Direction.OUTGOING, "kind": "ready", "status": Status.ISSUED, "issuer": Issuer.DIRECTOR,
                "year": INSIDE.year, "number": next(self.numbers), "dated_on": INSIDE, "subject": "طلب بيانات شهرية",
                "addressee": "فروع الشركة", "created_by": self.director, **fields,
            })
            for _row in range(count)
        ])

    def test_facts_under_the_title(self):
        self.numbered()
        page = self.pages(self.deputy)[0]
        for text in (
            DEPARTMENT, "كشف سجل البريد", "الاتجاه: الصادر والوارد", "الفترة: من 2026/03/01 إلى 2026/03/31", "عدد القيود: 1", "ولّده: deputy",
            "يشمل ما يحق للمولِّد الاطلاع عليه", "صفحة 1 من 1",
        ):
            self.assertIn(text, page.text)
        self.assertRegex(page.text, r"وقت التوليد: \d{4}/\d\d/\d\d \d\d:\d\d")

    def test_long_register_repeats_header(self):
        """كل صفحة بالورقة وعنوان الاتجاه وترويسة الجدول ورقمها، وكل قيد مرة واحدة بترتيبه."""
        self.bulk(120)
        pages = self.pages(direction=Direction.OUTGOING)
        self.assertGreater(len(pages), 2)
        for number, page in enumerate(pages, 1):
            self.assertEqual(len(page.of_class("paper")), 1)
            for text in ("البريد الصادر", "العدد", "التاريخ", "الجهة", "الموضوع", "المهمة", "الحالة", f"صفحة {number} من {len(pages)}"):
                self.assertIn(text, page.text)
        printed = [int(number) for page in pages for number in re.findall(r"4/1/(\d+)", page.text)]
        self.assertEqual(printed, list(range(1, 121)))
        self.assertEqual([page.overflowing() for page in pages], [[]] * len(pages))

    def test_paper_size_and_bundled_fonts(self):
        self.numbered(subject="كتاب ISO 27001 ✔")
        content, _count = render_register_pdf(self.director, direction=BOTH, date_from=FIRST, date_to=LAST)
        page = PdfReader(io.BytesIO(content)).pages[0]
        self.assertEqual([round(float(side) * 25.4 / 72) for side in page.mediabox[2:]], [210, 297])
        fonts = {font.get_object()["/BaseFont"].split("+")[-1] for font in page["/Resources"]["/Font"].values()}
        self.assertEqual({name for name in fonts if not name.startswith(("Naskh", "Latin", "Symbols"))}, set())
        self.assertIn("4/1/1", " ".join(visual_lines(content)))

    def test_mixed_words_keep_their_order(self):
        self.numbered(subject="كتاب 1,250.50 $ عن ISO 27001:2022", addressee="شركة Example Co. (بغداد)")
        content, _count = render_register_pdf(self.director, direction=BOTH, date_from=FIRST, date_to=LAST)
        printed = " ".join(visual_lines(content))
        for text in ("1,250.50 $", "ISO 27001:2022", "Example Co", "2026/03/15"):
            self.assertIn(text, printed)

    def test_nothing_leaves_its_column_or_page(self):
        """أطول نص تقبله الحقول، بلا فراغ وبحروف عريضة وبرموز يُطبع رقمها."""
        for day, (text, printed) in enumerate(
            (("كلمة " * 100, "كلمة"), ("س" * 500, "س"), ("W" * 500, "W"), ("م/" * 250, "م/"), (UNCOVERED[0] * 500, "[U+2705]")), 1
        ):
            with self.subTest(text=text[:10]):
                on = date(2026, 1, day)
                self.numbered(on=on, subject=text, addressee=text)
                pages = self.pages(direction=Direction.OUTGOING, date_from=on, date_to=on)
                self.assertEqual([page.overflowing() for page in pages], [[]] * len(pages))
                for page in pages:
                    cell_ends = [box.position_y + box.border_height() for box in page.boxes if type(box).__name__ == "TableCellBox"]
                    self.assertLessEqual(max(cell_ends, default=0), (297 - BOTTOM) * 96 / 25.4 + 1)
                    for box in page.boxes:
                        if type(box).__name__ == "TableCellBox" and box.colspan == 1:
                            self.assertLess(min(abs(box.position_x - column) for column in COLUMNS), 1.5)
                whole = "".join(page.text for page in pages).replace(" ", "")
                self.assertGreaterEqual(whole.count(printed), 2 * text.strip().count(printed) if printed in text else 1000)

    def test_register_is_arabic_in_both_languages(self):
        self.numbered(Direction.INCOMING, party_type=PartyType.INTERNAL, party_entity=self.entity, party_name="جهة")
        self.numbered(Direction.INCOMING, party_type=PartyType.CENTRAL_BANK)
        with mock.patch("django.utils.timezone.now", return_value=self.director.created_at):
            arabic = self.html()[0]
            with translation.override("en"):
                english = self.html()[0]
                self.assertEqual(translation.get_language(), "en")
        self.assertEqual(english, arabic)
        self.assertEqual([row[2] for row in cells(english)], ["جهة", "البنك المركزي العراقي"])

    def test_hostile_subject_is_escaped(self):
        self.numbered(subject=HOSTILE, addressee=HOSTILE)
        html, _count = self.html()
        self.assertNotIn("<script", html)
        self.assertNotIn("file:///etc", re.sub(r"&lt;.*?&gt;", "", html))
        self.assertIn("&lt;script&gt;", html.translate(ISOLATES))
        page = lay_out(html)[0]
        self.assertIn('{% now "Y" %}', page.text)
        self.assertEqual(html.count("<img"), 1)
