"""الورقة الرسمية وتوليد PDF الكتاب (docs/specs/correspondence.md §7.1 و§7.3 و§7.5).

النص والمواضع تُقرأ من صفحات WeasyPrint بعد تخطيطها، كما في اختبارات قالب التقرير.
"""
import io
import re
import shutil
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path
from unittest import mock, skipUnless

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.utils import translation
from PIL import Image
from pypdf import PdfReader

from apps.correspondence import letters
from apps.correspondence.letters import LetterContent, LetterPdfError, render_letter_pdf
from apps.reports import pdf as pdf_service
from tests.test_report_template_v2 import (
    INVISIBLE,
    MIXED,
    PHRASES,
    SYMBOLS,
    UNCOVERED,
    UNITS,
    UNSEEN,
    assert_whole,
    lay_out,
    shifted,
    typed_lines,
    visual_lines,
)

APP = Path(letters.__file__).parent
TEMPLATES = settings.BASE_DIR / "templates_pdf"
DEPARTMENT = "قسم الرقابة والتدقيق الداخلي"
HOSTILE = '<img src="file:///etc/passwd"><script>x</script>{{ body }}{% now "Y" %} & "علامة"'


def words(count, start=0):
    """كلمات مرقّمة، فيُعرف ما ضاع منها وما تكرر."""
    return " ".join(f"كلمة{number}" for number in range(start, start + count))


def content(**fields):
    return LetterContent(**{
        "addressee": "السيد مدير قسم تجريبي المحترم",
        "subject": "تدقيق أعمال قسمكم.",
        "body": "فقرة أولى من نص تجريبي.\nفقرة ثانية من نص تجريبي.",
        "signatory_name": "اسم تجريبي للموقّع",
        "signatory_title": "مدير قسم الرقابة والتدقيق الداخلي",
        "reference": "4/1/40",
        "dated_on": date(2026, 12, 23),
        **fields,
    })


@skipUnless(pdf_service.weasyprint_available(), "WeasyPrint (pango) unavailable")
class LetterTestCase(SimpleTestCase):
    def html(self, letter, draft=False):
        with mock.patch("apps.reports.pdf.html_to_pdf", side_effect=lambda html: html.encode()):
            return render_letter_pdf(letter, draft=draft).decode()

    def pages(self, letter, draft=False):
        return lay_out(self.html(letter, draft), fixed=True)

    def assertBundledFontsOnly(self, letter):
        fonts = set()
        for page in PdfReader(io.BytesIO(render_letter_pdf(letter, draft=True))).pages:
            fonts |= {font.get_object()["/BaseFont"].split("+")[-1] for font in page["/Resources"]["/Font"].values()}
        self.assertTrue(fonts)
        self.assertEqual({name for name in fonts if not name.startswith(("Naskh", "Latin", "Symbols"))}, set())
        return fonts

    def assertComplete(self, pages, body):
        printed = re.findall(r"كلمة\d+", " ".join(page.text for page in pages))
        self.assertEqual(printed, re.findall(r"كلمة\d+", body))

    def assertSigned(self, pages):
        """التوقيع كله في الصفحة الأخيرة وحدها، ومعه سطران على الأقل من النص."""
        self.assertEqual([len(page.of_class("sig")) for page in pages], [0] * (len(pages) - 1) + [1])
        last = pages[-1]
        self.assertEqual(len(last.of_class("thx")), 1)
        lines = [box for box in last.boxes if type(box).__name__ == "LineBox" and "text" in box.element.get("class", "").split()]
        self.assertGreaterEqual(len(lines), 2)
        signature = last.of_class("sig")[0]
        self.assertLessEqual(signature.position_y + signature.margin_height(), (297 - 27) * 96 / 25.4 + 1)


class LetterContentTests(LetterTestCase):
    def test_text_and_number_on_the_page(self):
        letter = content()
        pages = self.pages(letter)
        self.assertEqual(len(pages), 1)
        for text in (
            DEPARTMENT, "4/1/40", "2026/12/23", f"إلى/ {letter.addressee}", f"م/ {letter.subject}", "تحية طيبة..",
            "فقرة أولى من نص تجريبي.", "فقرة ثانية من نص تجريبي.", letter.signatory_name, letter.signatory_title,
        ):
            self.assertIn(text, pages[0].text)
        self.assertEqual(len(pages[0].of_class("text")), 2)
        reader = PdfReader(io.BytesIO(render_letter_pdf(letter, draft=False)))
        self.assertEqual([round(float(side) * 25.4 / 72) for side in reader.pages[0].mediabox[2:]], [210, 297])
        text = reader.pages[0].extract_text()
        self.assertIn("4/1/40", text)
        self.assertIn("2026/12/23", text)

    def test_blank_lines_are_not_paragraphs(self):
        pages = self.pages(content(body="\n أولى \r\n\n \t\u200f\u00a0\nثانية\u2028ثالثة\n\u200f\n"))
        self.assertEqual(len(pages[0].of_class("text")), 3)

    def test_draft_mark_only_in_drafts(self):
        long = content(body=words(900), reference="", dated_on=None)
        for page in (drafts := self.pages(long, draft=True)):
            self.assertEqual(len(page.of_class("wm")), 1)
            self.assertIn("مسودة", page.text)
            self.assertNotIn("None", page.text)
        self.assertGreater(len(drafts), 1)
        for page in self.pages(content(body=words(900))):
            self.assertEqual(page.of_class("wm"), [])
            self.assertNotIn("مسودة", page.text)

    def test_draft_without_a_signatory(self):
        """مسودة بدء بلا مدير محدد تُعاين بلا موقّع (نقطة الصمود 4 في الخطة)."""
        pages = self.pages(content(signatory_name="", signatory_title=""), draft=True)
        self.assertIn("فقرة أولى", pages[0].text)
        self.assertNotIn("None", pages[0].text)

    def test_second_page_repeats_paper_and_number(self):
        letter = content(body=words(900))
        pages = self.pages(letter)
        self.assertGreaterEqual(len(pages), 2)
        for page in pages:
            for name, text in (("dep", DEPARTMENT), ("no", "4/1/40"), ("dt", "2026/12/23")):
                self.assertEqual(["".join(box.text for box in found.descendants() if hasattr(box, "text")).translate(UNSEEN) for found in page.of_class(name)], [text])
            papers = page.of_class("paper")
            self.assertEqual(
                [tuple(round(side * 25.4 / 96) for side in (box.position_x, box.position_y, box.width, box.height)) for box in papers],
                [(0, 0, 210, 297)],
            )
        for page in PdfReader(io.BytesIO(render_letter_pdf(letter, draft=False))).pages:
            self.assertEqual([image.image.size for image in page.images], [(2480, 3508)])

    def test_signature_keeps_two_lines_of_text(self):
        """بكل طول حول حد الصفحة: نص من فقرات، وفقرة أخيرة من سطر، وفقرة واحدة أطول من صفحة."""
        many = "\n".join(words(30, start) for start in range(0, 270, 30))
        crossed = set()
        for count in range(0, 200, 20):
            tail = words(count, 270)
            for name, body in (
                ("فقرات", f"{many}\n{tail}"),
                ("آخرها سطر", f"{words(90)}\n{words(count + 60, 90)}\nكلمة{count + 150}"),
                ("أسطر مفردة", "\n".join(f"كلمة{number}" for number in range(8 + count // 20))),
                ("أطول من صفحة", f"{words(20)}\n{words(500 + count, 20)}"),
            ):
                with self.subTest(name, count=count):
                    pages = self.pages(content(body=body))
                    self.assertComplete(pages, body)
                    self.assertSigned(pages)
                    crossed.add((name, len(pages)))
        for name in ("فقرات", "آخرها سطر", "أسطر مفردة"):
            self.assertGreaterEqual(len({count for found, count in crossed if found == name}), 2, name)

    def test_long_addressee_and_subject(self):
        letter = content(addressee=words(60), subject=words(60, 60), body=words(200, 120))
        pages = self.pages(letter)
        self.assertComplete(pages, words(320))
        self.assertSigned(pages)
        box = [box for box in pages[0].boxes if type(box).__name__ == "TextBox" and "كلمة" in box.text]
        self.assertTrue(all(21 * 96 / 25.4 < line.position_x and line.position_x + line.width < 189 * 96 / 25.4 for line in box))

    def test_word_longer_than_a_line_stays_on_the_paper(self):
        pages = self.pages(content(body="A" * 300, addressee="B" * 200, subject="C" * 200, signatory_title="D" * 90))
        for box in (box for page in pages for box in page.boxes if type(box).__name__ == "TextBox"):
            self.assertGreaterEqual(box.position_x, 0)
            self.assertLessEqual(box.position_x + box.width, 210 * 96 / 25.4)
        self.assertEqual("".join(page.text for page in pages).count("A"), 300)

    def test_user_markup_is_escaped(self):
        """نص المستخدم يُطبع كما هو في كل خانة، ولا ينفَّذ وسماً ولا قالباً."""
        letter = content(**dict.fromkeys(("addressee", "subject", "body", "signatory_name", "signatory_title", "reference"), HOSTILE))
        html = self.html(letter)
        self.assertNotIn("<script", html)
        self.assertEqual(html.count("<img"), 1)  # صورة الورقة وحدها
        self.assertEqual(html.count("&lt;script&gt;"), 6)
        text = re.sub(r"\s", "", "".join(page.text for page in lay_out(html, fixed=True)))  # السطر قد ينقسم داخل الوسم
        for part in ("<script>x</script>", "{{body}}", '{%now"Y"%}'):
            self.assertEqual(text.count(part), 6, part)

    def test_arabic_under_english_interface(self):
        arabic = self.html(content(), draft=True)
        with translation.override("en"):
            self.assertEqual(self.html(content(), draft=True), arabic)
        self.assertIn('lang="ar" dir="rtl"', arabic)

    def test_compound_words_are_isolated_whole(self):
        """عزل بعض الكلمة يقلب ترتيبها: «report_v2.xlsx» كانت تُطبع «v2.xlsx_report»."""
        for word in ("4/1/40", "2026-7-12", "report_v2.xlsx", "https://example.com/a_b?c=1", "+964-1-555", "+964", "a_b@example.com", "C:\\dir"):
            with self.subTest(word):
                self.assertIn(f"\u2066{word}\u2069", self.html(content(body=f"نص {word} نص")))

    def test_words_print_in_their_typed_order(self):
        """كما في التقرير، وبالجدول نفسه (tests/test_report_template_v2.py)."""
        lines, expected = typed_lines()
        printed = visual_lines(render_letter_pdf(content(body=lines), draft=False))
        self.assertEqual(Counter(expected) - Counter(printed), Counter())

    def test_order_holds_at_every_line_break(self):
        noise = Counter(visual_lines(render_letter_pdf(content(), draft=False)))
        for word in (*UNITS, *PHRASES):
            with self.subTest(word):
                assert_whole(self, visual_lines(render_letter_pdf(content(body=shifted(word)), draft=False)), noise, word)

    def test_every_field_isolates_whole_words(self):
        word = "$1,250,000.50"
        fields = ("addressee", "subject", "body", "signatory_name", "signatory_title")
        printed = visual_lines(render_letter_pdf(content(**dict.fromkeys(fields, f"قبل {word} بعد")), draft=False))
        self.assertEqual(" ".join(printed).count(word), 5)

    def test_numbers_and_latin_keep_their_order(self):
        letter = content(body="نشير إلى كتابنا ذي العدد (4/1/40) والكتاب 2026-7-12 ونظام SWIFT-MT103.")
        text = re.sub(r"\s+", "", PdfReader(io.BytesIO(render_letter_pdf(letter, draft=False))).pages[0].extract_text())
        self.assertEqual(text.count("4/1/40"), 2)
        for value in ("2026-7-12", "SWIFT-MT103"):
            self.assertIn(value, text)


class LetterCharacterTests(LetterTestCase):
    """كالتقرير: لا خط من الخادم، ولا رمز يضيع صامتاً، ولا رفض."""

    FIELDS = ("addressee", "subject", "body", "signatory_name", "signatory_title")

    def test_no_system_font_embedded(self):
        text = MIXED + "— «اقتباس» [1] 5 > 3 & 100% 1- أول… A/B @ x_y ٣٤ ٪؟ " + SYMBOLS
        fonts = self.assertBundledFontsOnly(content(**dict.fromkeys(self.FIELDS, text)))
        self.assertTrue(any(name.startswith("Symbols") for name in fonts))
        page_text = " ".join(page.text for page in self.pages(content(**dict.fromkeys(self.FIELDS, text))))
        for character in SYMBOLS.replace("\ufe0f", ""):
            self.assertGreaterEqual(page_text.count(character), 5, character)

    def test_uncovered_characters_print_their_number(self):
        letter = content(**dict.fromkeys((*self.FIELDS, "reference"), UNCOVERED + "".join(pdf_service.WORD_SYMBOLS)))
        self.assertBundledFontsOnly(letter)
        pages = self.pages(letter)
        text = " ".join(page.text for page in pages).translate(UNSEEN)
        for marker in ("[U+2705]", "[U+1F680]", "[U+E000]", "[U+0378]", "•"):
            self.assertEqual(text.count(marker), 5 + len(pages), marker)  # والعدد في كل صفحة

    def test_line_of_one_uncovered_character_is_not_lost(self):
        text = " ".join(page.text for page in self.pages(content(body="نص\n\u2705\n\uf0b7\n\u06dd"))).translate(UNSEEN)
        for character in ("[U+2705]", "•", "\u06dd"):
            self.assertIn(character, text)

    def test_bold_parts_use_the_bold_coverage(self):
        """رمز في الخط العادي وحده يُطبع في النص بشكله، وفي الأجزاء العريضة برقمه."""
        code = min(code for code in pdf_service._covered(False) - pdf_service._covered(True) if chr(code).isprintable() and code > 0x2000)
        text = self.pages(content(**dict.fromkeys(self.FIELDS, chr(code))))[0].text.translate(UNSEEN)
        self.assertEqual((text.count(chr(code)), text.count(f"[U+{code:04X}]")), (1, 4))

    def test_invisible_characters_print_nothing(self):
        letter = content(**dict.fromkeys(self.FIELDS, f"قبل{INVISIBLE}بعد"))
        self.assertBundledFontsOnly(letter)
        html = self.html(letter)
        for character in "\x01\x07\u115f\u3164\ufe0f":
            self.assertNotIn(character, html)


class LetterFailureTests(LetterTestCase):
    def assertRefused(self):
        with self.assertLogs("apps.correspondence.letters", "ERROR") as logs, self.assertRaises(LetterPdfError) as caught:
            render_letter_pdf(content(), draft=False)
        self.assertIsNotNone(caught.exception.__cause__)
        self.assertIsNotNone(logs.records[0].exc_info)
        return logs.output[0]

    def test_generation_error_is_wrapped(self):
        for target in ("apps.reports.pdf.html_to_pdf", "apps.correspondence.letters.render_to_string"):
            for error in (RuntimeError("عطل أصلي"), pdf_service.PdfUnavailableError("عطل أصلي"), OSError("عطل أصلي")):
                with self.subTest(target, error=error), mock.patch(target, side_effect=error):
                    self.assertIn("عطل أصلي", self.assertRefused())

    def damaged(self, source, folder):
        """(الاسم، نسخة تالفة) لكل صورة تلف: مفقود، وفارغ، ومبتور، ومحتوى آخر، وبايتات متغيرة."""
        original = source.read_bytes()
        middle = len(original) // 2
        for name, data in (
            ("مفقود", None), ("فارغ", b""), ("مبتور", original[:middle]), ("ليس هو", b"<html></html>"),
            ("تالف", original[:middle] + bytes(byte ^ 0xFF for byte in original[middle : middle + 64]) + original[middle + 64 :]),
        ):
            target = Path(folder) / source.name
            target.unlink(missing_ok=True)
            if data is not None:
                target.write_bytes(data)
            yield name, target

    def test_missing_or_damaged_paper_or_font_refused(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch("apps.reports.pdf.html_to_pdf") as generated:
            for damage, path in self.damaged(letters.PAPER, folder):
                with self.subTest("paper.png", damage=damage), mock.patch.object(letters, "PAPER", path):
                    self.assertRefused()
            fonts = Path(folder) / "fonts"
            shutil.copytree(settings.PDF_FONTS_DIR, fonts)
            with override_settings(PDF_FONTS_DIR=fonts):
                for source in sorted(settings.BASE_DIR.joinpath("deploy", "fonts").glob("*.[tw]*f*")):
                    for damage, _path in self.damaged(source, fonts):
                        with self.subTest(source.name, damage=damage):
                            self.assertRefused()
                    shutil.copy(source, fonts)
            generated.assert_not_called()

    def test_paper_of_another_shape_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "paper.png"
            for size in ((3508, 2480), (1, 1)):
                Image.new("P", size).save(path)
                with self.subTest(size), mock.patch.object(letters, "PAPER", path):
                    self.assertRefused()

    def test_every_font_of_the_template_is_checked(self):
        used = set(re.findall(r"font_dir }}/([\w.-]+)", (TEMPLATES / letters.TEMPLATE).read_text()))
        self.assertEqual(used, set(letters.FONTS))


class LetterIsolationTests(SimpleTestCase):
    def test_no_template_shared_with_reports(self):
        """لا وراثة ولا تضمين بين قوالب الكتب وقوالب التقارير، ولا يذكر أحدهما الآخر (§7.5)."""
        for folder, other in (("correspondence", "reports"), ("reports", "correspondence")):
            paths = sorted((TEMPLATES / folder).rglob("*.html"))
            self.assertTrue(paths)
            for path in paths:
                with self.subTest(path.name):
                    source = path.read_text()
                    self.assertNotRegex(source, r"{%\s*(extends|include)\b")
                    self.assertNotIn(f"{other}/", source)
        self.assertTrue(letters.TEMPLATE.startswith("correspondence/"))
        self.assertNotIn("reports/", (APP / "letters.py").read_text())
        for path in (settings.BASE_DIR / "apps" / "reports").rglob("*.py"):
            self.assertNotIn("correspondence/letter", path.read_text(), path.name)

    def test_paper_is_the_only_owner_asset(self):
        self.assertEqual([path.name for path in letters.PAPER.parent.iterdir()], ["paper.png"])
        others = [
            path for folder in (APP, TEMPLATES) for path in folder.rglob("*")
            if path.is_file() and path.suffix not in (".py", ".pyc", ".html") and path != letters.PAPER
        ]
        self.assertEqual(others, [])
        data = letters.PAPER.read_bytes()
        self.assertLessEqual(len(data), 60 * 1024)
        self.assertEqual(self.chunks(data), {b"IHDR", b"PLTE", b"IDAT", b"IEND"})  # بلا بيانات وصفية

    def chunks(self, data):
        found, position = set(), 8
        while position < len(data):
            found.add(data[position + 4 : position + 8])
            position += 12 + int.from_bytes(data[position : position + 4], "big")
        self.assertEqual(position, len(data))  # ولا بايتات بعد نهاية الصورة
        return found
