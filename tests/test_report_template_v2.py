"""قالب تقرير نتائج التدقيق المطابق لنموذج المالك، واختيار القالب لكل حالة (PRD 4.8، docs/specs/correspondence.md §12.2–12.3).

النص والمواضع تُقرأ من صفحات WeasyPrint بعد تخطيطها: خط Noto Naskh يرسم الحرف هيكلاً ونقاطاً، فلا يُستخرج نصه العربي من الملف سليماً.
"""
import copy
import hashlib
import importlib
import io
import random
import re
import tempfile
import time
from collections import Counter
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock, skipUnless

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone, translation
from PIL import Image
from pypdf import PdfReader
from pypdf.generic import ContentStream

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.correspondence.models import Entry
from apps.engagements.models import Engagement, EngagementStatus
from apps.findings.models import (
    RISK_SEVERITY_MATRIX,
    Finding,
    Impact,
    Likelihood,
    RiskCategory,
    RootCauseCategory,
    Severity,
    Source,
    Status,
    compute_severity,
)
from apps.reports import pdf as pdf_service
from apps.reports import views as report_views
from apps.reports.bidi import UNIT_LENGTH, isolate_words
from apps.reports.models import PeriodicReport, ReportPreparer, ReportState, ReportTextVersion, ReportType, ReportVersion
from apps.reports.pdf import html_to_pdf
from apps.settings_i18n.models import SystemSettings
from tests.base import REPORT_DETAILS, make_user, open_register, race
from tests.test_correspondence_archive import DECEMBER
from tests.test_correspondence_reports import text_of
from tests.test_report_actions import url_in
from tests.test_report_period_meeting import NO_MEETING, NO_PERIOD, DetailsTestCase
from tests.test_report_preparers import SerializedReportTestCase

on_postgres = skipUnless(connection.vendor == "postgresql", "المحفِّزات والأقفال في PostgreSQL وحدها")
with_weasyprint = skipUnless(pdf_service.weasyprint_available(), "WeasyPrint (pango) unavailable")

OLD_REPORT = {"report_type": ReportType.ENGAGEMENT_RESULTS, "period_year": 2026, "report_number": 5, "period_quarter": "q4",
              "get_period_quarter_display": "الربع الرابع"}
OLD_SNAPSHOT = {
    "schema": 1,
    "report": OLD_REPORT,
    "engagement": {"title_ar": "مهمة <ثابتة>", "linked_entity": {"name_ar": "جهة"}, "lead_supervisor": {"full_name": "المشرف"}},
    "engagement_ref": "1-4-2026-Q4-2026",
    "findings": [
        {"number": "1.1", "finding_number": "1", "title": "عنوان", "statement": "الواقع", "cause": "سببها", "effect": "أثر",
         "recommendation": "توصية", "severity": "high", "severity_label": "عالي", "is_material": True,
         "risk_category_label": "التركيز", "status_label": "معتمدة"},
    ],
    "texts": {"introduction": "سطر\nوسطر", "clarifications": "1- إيضاح"},
}
OLD_ANNUAL = {
    **OLD_SNAPSHOT,
    "report": {**OLD_REPORT, "report_type": ReportType.ANNUAL_INTERNAL_AUDIT},
    "engagement": None,
    "findings": [],
    "annual_kpis": {
        "regulatory": [{"key": "a", "value": 1, "extra": 3, "target": 0, "ok": False}],
        "performance": [{"key": "b", "value": None, "target": 80, "ok": True, "series": [{"quarter": "Q1", "count": 2}]}],
    },
    "annual_opinion": {"body": "رأي", "prepared_by": "أول", "approved_by": "ثانٍ", "approved_at": "2026-12-20T10:00:00+00:00"},
    "next_year_plan": {"title_ar": "خطة", "year": 2027, "get_status_display": "فعّالة", "external_decision_ref": "2026-7-12"},
}
# بصمة HTML الذي كان 0.27.0 يولّده من المدخلات أعلاه، ومجلد الخطوط فيه «FONTS»
OLD_HTML = {
    "annual ar 2": "1f7c9df96a5ad1078b92fbaf27b06058a7ffb2b8b908ce90771541b9a2a6e7e5",
    "annual ar None": "09b4cf22469210242ba82554a02da07c45bddf676daf3f12c75b737542235e18",
    "annual en 2": "fdc11bcfcfc7df89104c73788d60f4ad2de526ec50e34dffbaaa5250b751752a",
    "annual en None": "a4f610ea20e178b53e8c4858ca1a9b2898d474e29368b93dcbe5d9eac2653df6",
    "results ar 2": "dc8a7e53fbd2e758d601cdff591c490fca78b62bb8a9806386730a3642af8810",
    "results ar None": "7e3f1347454de5500a8e8822e397971590404908927d32fd4863f9b43dce12e3",
    "results en 2": "0691786626b15c2dead5b637a058d981f8c1135316151d7d7bc4c0f3ffc32d10",
    "results en None": "b37e7350c30ff4296f06d7d502b439b0ad427d8c50cab03d590b6ae3aa7f61cd",
}


class UnchangedTemplatesTests(SimpleTestCase):
    maxDiff = None

    def html(self, report_type, snapshot, version_no):
        report = PeriodicReport(report_type=report_type, period_year=2026, report_number=5, template_family="legacy")
        with mock.patch("apps.reports.pdf.html_to_pdf", side_effect=lambda html: html):
            html = pdf_service.render_report_pdf_bytes(report, watermarked=True, version_no=version_no, snapshot=snapshot)
        return html.replace(settings.PDF_FONTS_DIR.as_uri(), "FONTS")

    def test_legacy_and_annual_html_unchanged(self):
        found = {}
        for name, report_type, snapshot in (
            ("results", ReportType.ENGAGEMENT_RESULTS, OLD_SNAPSHOT), ("annual", ReportType.ANNUAL_INTERNAL_AUDIT, OLD_ANNUAL),
        ):
            for lang in ("ar", "en"):
                for version_no in (None, 2):
                    with translation.override(lang):
                        html = self.html(report_type, snapshot, version_no)
                    found[f"{name} {lang} {version_no}"] = hashlib.sha256(html.encode()).hexdigest()
        self.assertEqual(found, OLD_HTML)


FORM_MARK, OLD_MARK = '<div class="frame">', "signature-line"
CLARIFICATIONS = "1-الإيضاح الأول\n2- الإيضاح الثاني\n3- أنواع الملاحظات:\nأ. قصور في التصميم\nب. قصور في التشغيل\nسطر بلا ترقيم\n5-10 ليست ترقيماً"
WORDS = "جملة تجريبية رقم KPI-7 لاختبار انقسام النص. "
SYMBOLS = "≥≤≠→←✓✔●○■▪şğΩЖй⚡⚫♿✔\ufe0f"
INVISIBLE = "\t\n\x01\x07\x85\u200b\u200c\u200d\u2060\u2066\u2069\u200f\ufeff\u00ad\ufe0e\ufe0f\u3000\u115f\u3164"
UNSEEN = dict.fromkeys((0x2066, 0x2067, 0x2068, 0x2069, 0xFE0E))  # عزل الاتجاه وطلب الشكل النصي
UNCOVERED = "\u2705 \U0001f680 漢字漢字 \U0001f468\U0001f3fd\u200d\U0001f469 1\ufe0f\u20e3 \ue000 \U0001f1ee\U0001f1f6 س\u20e3 \u0378"
MIXED = "Mixed TEXT مع نص عربي 2026/01/02 و SWIFT-MT103 و 15% "
# كلمات غير عربية تُطبع بترتيبها المكتوب داخل نص عربي، في التقرير والكتاب
TYPED = (
    "report_v2.xlsx", "2026_Q1", "report_v2(1).xlsx", "2026_Q1-(v2).pdf", "C:\\dir\\a_b.txt", "__init__.py", "SWIFT-MT103", "C++",
    "https://example.com/a_b?c=1&d=2", "https://example.com/", "https://example.com/a/", "https://example.com/?a=1;b#x!y", "a_b@example.com",
    "+964", "+9647701234567", "+964-770-123-4567", "+964 770 123 4567",
    "4/1/40", "1-4-2026", "2026-7-12", "2026/01/02", "2026/01/02-2026/02/03", "10:30", "٤/١/٤٠", "١-٤-٢٠٢٦",
    "5-10", "5–10", "٥-١٠", "10-20%", "10%-20%", "10%–20%", "15%-20%", "15%", "12.5%", "+5%", "-5%", "-5.5%", "±2.5%", "١٠٪-٢٠٪", "%15-%20",
    "100,000", "1,250.50", "1,250,000.50", "5,000-7,000", "1,250.50–7,000.75", "$1,000.50", "-$1,000.50", "1,000.50$", "€1,000", "1,000€-2,000€",
    "١٬٢٥٠٫٥٠", "١٬٢٥٠٬٠٠٠٫٥٠", "-١٢٫٥٪", "٥٬٠٠٠-٧٬٠٠٠", "1،250،000.50",
    "Core Banking v2.0", "ISO 27001:2022", "VISA (5-10)",
    # آلاف مفصولة بمسافة: عادية وثابتة وثابتة ضيقة ورفيعة
    "1 250 000", "1 250", "25 000", "1\u00a0250\u00a0000", "1\u202f250\u202f000", "1\u2009250\u2009000", "١ ٢٥٠ ٠٠٠", "٢٥\u00a0٠٠٠٫٥٠",
    "1 250 000.50", "1 250 000,50", "-1 250 000", "+1 250 000", "±25 000", "$1 250 000.50", "-$1 250 000", "1 250 000€", "12 500%",
    "1 250 000-2 500 000", "500–1 250 000", "1 250.50-2 000.75", "$1 000-$2 000", "USD 1 250 000", "+964 7701 234 567", "+964 1 234 567",
    # وأي أرقام بينها مسافة واحدة، ومنها القوائم، وما قبل العبارة اللاتينية
    "100 200 300", "7 25 100 200", "2026 12 26", "1 250 000 15", "4/1/40 250",
    "0770 123 4567", "00964 770 123 4567", "0012 3456 7890 1234", "4111 11** **** 1111", "4111 11XX XXXX 1111", "**** 1111",
    "1 USD = 1,310.50 IQD", "10 x 20", "١٠ x ٢٠", "USD -1,250.50", "-1,250.50 USD", "1 250 000 USD", "$ 1,250.50", "-1,250.50 $",
)
# وما يخص الجملة يبقى في جهتها: النص، وما يُطبع منه من اليسار إلى اليمين بلا الكلمات العربية
IN_SENTENCE = (
    ("بلغ $1,000.50.", ".$1,000.50"),
    ("بلغ 1,250,000.50، ثم", "،1,250,000.50"),
    ("(بلغ 15%-20%)", "(15%-20% )"),
    ("راجع https://example.com/.", ".https://example.com/"),
    ("الكتاب (4/1/40).", ".(4/1/40)"),
    ("هاتف +964 770 123 4567.", ".+964 770 123 4567"),
    ("(هاتف +964 770 123 4567)", "(+964 770 123 4567 )"),
    ("نظام ISO 27001:2022.", ".ISO 27001:2022"),
    ("بين 5–10، أو ١٠٪-٢٠٪.", ".١٠٪-٢٠٪ ،5–10"),
    ("والرقم4/1/40م", "4/1/40"),
    ("بالملف(report_v2.xlsx)", "(report_v2.xlsx)"),
    ("ملف report_v2.xlsx؟", "؟report_v2.xlsx"),
    ("الرقم-5.5", "5.5-"),
    ("بين -5% و-3%", "-3% -5%"),
    ("من 10 - 20 يوماً", "20 - 10"),
    ("ملفا a_b.txt، c_d.txt", "c_d.txt ،a_b.txt"),
    ("ملفا a_b.txt, c_d.txt", "c_d.txt ,a_b.txt"),
    ("5- البند", "-5"),
    ("بلغ 1 250 000.", ".1 250 000"),
    ("(بلغ 25 000)، ثم", "،(25 000 )"),
    ("وبلغت1 250 000دينار", "1 250 000"),
    ("من 1 250 000 إلى 2 500 000", "2 500 000 1 250 000"),
    ("بين 1 250 - 2 500", "2 500 - 1 250"),
    ("في 2026 مبلغ 1 250 000 IQD", "1 250 000 IQD 2026"),
    ("بين 10 - 20 USD", "20 USD - 10"),
    ("1- ISO 27001", "ISO 27001 -1"),
    ("(1) ISO 27001:2022", "ISO 27001:2022 (1)"),
    ("البند 5. ISO 27001:2022", "ISO 27001:2022 .5"),
    ("* 5 بنود", "5 *"),
    ("بمسافتين 1  250", "250 1"),
)


class Page:
    """صفحة بعد تخطيطها: نصها كما يُقرأ، وصناديقها. و`fixed` تضم ما داخل المثبَّت في كل صفحة."""

    def __init__(self, page, fixed=False):
        self.boxes = list(page._page_box.descendants(placeholders=fixed))
        self.text = re.sub(r"\s+", " ", " ".join(box.text for box in self.boxes if type(box).__name__ == "TextBox"))
        self.text = re.sub("[\u200e\u2066-\u2069]", "", self.text)

    def of_class(self, name):
        """أول صندوق لكل عنصر من هذا الصنف؛ ما داخله من صناديق مجهولة يحمل العنصر نفسه."""
        first = {}
        for box in self.boxes:
            if box.element is not None and box.element_tag == box.element.tag and name in box.element.get("class", "").split():
                first.setdefault(box.element, box)
        return list(first.values())

    def overflowing(self):
        """نصوص خرجت عن خانتها عرضاً."""
        out = []
        for cell in self.boxes:
            if type(cell).__name__ == "TableCellBox":
                left, right = cell.position_x - 1, cell.position_x + cell.margin_width() + 1
                texts = [box for box in cell.descendants() if type(box).__name__ == "TextBox"]
                out += [box.text for box in texts if box.position_x < left or box.position_x + box.width > right]
        return out


def visual_lines(pdf):
    """أسطر الملف بترتيب رسم حروفها من اليسار إلى اليمين، بلا العربية: فيُعرف ما انقلب من الكلمات اللاتينية والأرقام."""
    reader, lines, height = PdfReader(io.BytesIO(pdf)), [], None
    for page in reader.pages:
        characters = {}
        for name, font in page["/Resources"]["/Font"].items():
            table = font.get_object()["/ToUnicode"].get_object().get_data().decode("latin-1")
            pairs = re.findall("<([0-9a-fA-F]+)> *<([0-9a-fA-F ]+)>", table)
            characters[name] = {int(glyph, 16): bytes.fromhex(text).decode("utf-16-be", "replace") for glyph, text in pairs}
        for operands, operator in ContentStream(page.get_contents(), reader).operations:
            if operator == b"Tm":
                if not lines or operands[5] != height:
                    lines.append("")
                height = operands[5]
            elif operator == b"Tf":
                font = characters[operands[0]]
            elif operator == b"TJ":
                for part in operands[0]:
                    if isinstance(part, (str, bytes)):
                        codes = getattr(part, "original_bytes", part)
                        lines[-1] += "".join(font.get(int.from_bytes(codes[at : at + 2], "big"), "") for at in range(0, len(codes), 2))
    return [" ".join(re.sub("[\u0621-\u065F\uFB50-\uFDFF\uFE70-\uFEFC\u200E\u202A-\u202E\u2060\u2066-\u2069]", "", line).split()) for line in lines]


def random_words(count=300):
    """كلمات عشوائية ثابتة البذرة من أرقام ولاتينية وفواصل، تبدأ وتنتهي بما يخص الكلمة؛ ثم مبالغ آلافها مفصولة بمسافة."""
    chance = random.Random(28)
    parts = "0123456789", "٠١٢٣٤٥٦٧٨٩", "abcXYZ"
    words = set()
    while len(words) < count:
        runs = ["".join(chance.choices(chance.choice(parts), k=chance.randint(1, 4))) for _ in range(chance.randint(2, 4))]
        word = runs[0]
        for run in runs[1:]:
            separator = "".join(chance.choices("-–_/.:@+&#=?%~\\,;!$*'\"|^<>٪٫٬€±", k=chance.randint(1, 2)))
            word += separator + (run if chance.random() < 0.8 else f"({run})")
        words.add(chance.choice(("", "", "+", "-", "$", "±")) + word + chance.choice(("", "", "%", "٪", "€")))
    for _ in range(60):
        space = chance.choice(" \u00a0\u202f\u2009")
        digits = chance.choice(parts[:2])
        groups = [chance.randint(1, 3), *[3] * chance.randint(1, 3)]
        amount = space.join("".join(chance.choices(digits, k=size)) for size in groups)
        words.add(chance.choice(("", "+", "-", "$", "-$", "±")) + amount + chance.choice(("", ".50", ",5", "٫٢٥")) + chance.choice(("", "%", "€")))
    return sorted(words)


def typed_lines():
    """كل كلمة في سطر بين كلمتين عربيتين، والمحددة منها أيضاً بين علامتي رمز بلا خط؛ وما يُنتظر أن يُطبع منها."""
    words = [*TYPED, *random_words()]
    lines = [f"قبل {word} بعد" for word in words] + [f"قبل \u2705{word}\u2705 بعد" for word in TYPED]
    expected = words + [f"[U+2705]{word}[U+2705]" for word in TYPED]
    return "\n".join([*lines, *(text for text, _ in IN_SENTENCE)]), [" ".join(line.split()) for line in [*expected, *(printed for _, printed in IN_SENTENCE)]]


# وحدات لا تنقسم بين سطرين، وعبارات أطول من الحد تنقسم ويبقى ترتيبها
UNITS = (
    "1 250 000.50", "-$1 250 000.50", "-$1,250.50", "1,250.50$", "+12.5%", "-5.5%", "**** 1111", "١ ٢٥٠ ٠٠٠", "USD -1,250.50", "-1,250.50 USD", "$ -1,250.50", "1 250 000 IQD",
    "+964 770 123 4567", "00964 770 123 4567", "0770 123 4567", "4111 11** **** 1111",
)
PHRASES = (
    "1 USD = 1,310.50 IQD", "10 x 20 x 30", "Core Banking v2.0 (5-10) C++", "Visa 5% - 10% (2026/01/02) +15%",
    " ".join(str(number) for number in range(100, 130)),
)


def shifted(word, lead=5):
    """الجملة نفسها تُزاح كلمة بعد كلمة، فيقع آخر السطر عند كل موضع من `word`. بلا رقم ولا حرف لاتيني غيرها."""
    return "\n".join("كلمة " * lead + "د " * shift + word + " بعد" for shift in range(SHIFTS))


SHIFTS = 60


def assert_whole(test, printed, noise, word):
    """أجزاء الكلمة على أسطرها المتتالية تعيدها كما كُتبت كل مرة، والوحدة لا تنقسم أصلاً. `noise` ما تطبعه الصفحة دونها."""
    pieces = [line for line in printed if line and line not in noise and not re.fullmatch(r"Page \d+ of \d+.*|.*Page \d+ of \d+", line)]
    test.assertEqual("".join(pieces).replace(" ", ""), (word * SHIFTS).replace(" ", ""))
    if word in UNITS:
        test.assertEqual(len(pieces), SHIFTS)
    else:
        test.assertGreater(len(pieces), SHIFTS + 3)


def lay_out(html, fixed=False):
    import weasyprint

    base_url = f"{settings.PDF_FONTS_DIR.as_uri()}/"
    document = weasyprint.HTML(string=html, base_url=base_url, url_fetcher=pdf_service.pdf_url_fetcher()).render()
    return [Page(page, fixed) for page in document.pages]


class FormTestCase(DetailsTestCase):
    """مهمة بنطاق ونصوص مُدارة. `self.rendered` ما طُبع من HTML، ويُخطَّط فعلاً بـ`lay_out`."""

    def setUp(self):
        super().setUp()
        Engagement.objects.filter(pk=self.engagement.pk).update(scope="نطاق التدقيق", title_ar="عنوان المهمة")
        self.engagement.refresh_from_db()
        self.text("introduction", "نص المقدمة")
        self.text("clarifications", CLARIFICATIONS)

    def text(self, key, body):
        on = timezone.localdate() - timedelta(days=1)
        later = timezone.now() + timedelta(seconds=ReportTextVersion.objects.count())  # الساعة ثابتة: بلا هذا يتساوى الإصداران
        version = ReportTextVersion.objects.create(text_key=key, body=body, effective_from=on, created_by=self.director)
        ReportTextVersion.objects.filter(pk=version.pk).update(created_at=later)
        return version

    def finding(self, title="عنوان الملاحظة الأولى", **fields):
        number = Finding.objects.count() + 1
        row = Finding(**{
            "engagement": self.engagement, "prepared_by": self.member_auditor, "finding_number": f"F-{number:03}", "title_ar": title,
            "statement": "نص الواقع", "cause": "السبب الجذري السري", "effect": "وصف الأثر", "recommendation_summary": "نص التوصية",
            "root_cause_category": RootCauseCategory.objects.get(code="procedures"), "finding_type": "operating_deficiency",
            "likelihood": Likelihood.LIKELY, "impact": Impact.HIGH, "source": Source.INTERNAL_AUDIT, "risk_category": RiskCategory.CONCENTRATION,
            **fields,
        })
        row._refresh_derived()
        row.status, row.approved_by, row.approved_at = Status.APPROVED, self.division_head, DECEMBER
        Finding.objects.bulk_create([row])
        return row

    def preview(self, report, actor=None, lang="ar"):
        return self.as_user(actor or self.viewer).get(url_in(lang, "reports:report_pdf", report.pk), follow=True)

    def previewed(self, report, lang="ar"):
        before = len(self.rendered)
        self.assertEqual(self.preview(report, lang=lang).status_code, 200)
        self.assertEqual(len(self.rendered), before + 1)
        return self.rendered[-1]

    def pages(self, report):
        return lay_out(self.previewed(report))

    def tamper(self, report, **changes):
        """عبث في القاعدة من مالك الجدول: يتجاوز محفِّز اللقطة."""
        rows = PeriodicReport.objects.filter(pk=report.pk)
        if connection.vendor != "postgresql":
            return rows.update(**changes)
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL session_replication_role = replica")
            rows.update(**changes)
            cursor.execute("SET LOCAL session_replication_role = origin")

    def with_snapshot(self, report, **changes):
        content = {**copy.deepcopy(report.approved_content), **changes}
        self.tamper(report, approved_content=content, approved_content_sha256=pdf_service.snapshot_sha256(content))
        return self.now(report)

    def assertForm(self, html):
        self.assertIn(FORM_MARK, html)
        self.assertNotIn(OLD_MARK, html)

    def assertOld(self, html):
        self.assertIn(OLD_MARK, html)
        self.assertNotIn(FORM_MARK, html)

    def assertBlockedFor(self, name, report, reason):
        """لا رقم ولا نسخة ولا حالة جديدة، والحدث بسببه."""
        state, versions, last, printed = report.state, report.versions.count(), self.last_number(), len(self.rendered)
        self.go(name, report, reason="تصويب")
        report = self.now(report)
        self.assertEqual((report.state, report.versions.count(), self.last_number(), len(self.rendered)), (state, versions, last, printed))
        event = self.events("report_issue_blocked").filter(object_id=str(report.pk)).latest("created_at")
        self.assertEqual(event.detail["reason"], reason)


class WordIsolationTests(SimpleTestCase):
    def test_ordinary_text_is_left_as_it_was(self):
        """ما لا ينقلب وحده لا يُعزل، فلا يتغير شكل اعتُمد."""
        text = "نص عربي، وMixed TEXT ثم 2026 يوماً (5) 10 - 20 «اقتباس» و/أو 1- أول… ____ - ✔\nسطر ثانٍ."
        self.assertEqual(isolate_words(text), text)

    def test_only_short_units_are_unbreakable(self):
        for word in (*UNITS, *(f"{unit}{'0' * 9}" for unit in ("1 000 000 000 ", "USD 1 000 000 000 "))):
            glued = re.sub("[\u2066\u2069\u202c\u202d\u200e\u2060]", "", isolate_words(word))
            self.assertEqual(glued, word.replace(" ", "\u00a0") if len(word) <= UNIT_LENGTH else glued)
            self.assertEqual(" " in glued, len(word) > UNIT_LENGTH)
        self.assertEqual(isolate_words("Core Banking v2.0").count("\u00a0"), 0)
        self.assertEqual(isolate_words("1 USD = 1,310.50 IQD").count("\u00a0"), 2)

    def test_only_isolates_are_added(self):
        words = "\n".join([*random_words(), *TYPED, *(text for text, _ in IN_SENTENCE)])
        for text in (words, words.replace("\n", " "), words.replace("\n", ""), MIXED * 3, UNCOVERED, "[U+2705][U+1F680]a[U+2705]b", ")(", "((a)", "a))", ""):
            printed = isolate_words(text)
            self.assertEqual(re.sub("[\u2066\u2069\u202c\u202d\u200e\u2060]", "", re.sub("[\u00a0\u2009]", " ", printed)), re.sub("[\u00a0\u2009]", " ", text.replace("\u2060", "")))
            self.assertEqual(printed.count("\u2066"), printed.count("\u2069"))

    def test_time_is_linear(self):
        """وقت المعالج لا الساعة، والحد واسع: التعبير السابق أخذ 25 ثانية لأربعين ألف حرف، ويتضاعف الوقت أربعاً بمضاعفة الطول."""
        size = 200_000
        for unit in ("a", "5", "٥", "_", "-", ".", "(", ")", "%", " ", "a_", "a ", "a. ", "(a", "+9 ", "+9 1 ", "5،", "5\u00a0", "100 ", "5 100 ", "100\u2009", "(5 100 ", "100 200-", "USD 1 ", "USD ", "5 $ ", "** ", "5 x ", "[U+", "[U+2705]", "ب-5", "-(a"):
            text = unit * (size // len(unit))
            for shape in (text, f"نص a{text}", f"{text}5 نص"):
                with self.subTest(unit=unit, start=shape[:3]):
                    started = time.process_time()
                    isolate_words(shape)
                    self.assertLess(time.process_time() - started, 30)


@with_weasyprint
class FormContentTests(FormTestCase):
    def test_v2_prints_every_section_of_the_form(self):
        self.finding()
        self.finding("عنوان الملاحظة الثانية", finding_type="design_deficiency", likelihood="rare", impact="minor")
        self.go("report_issue", self.approved_report())
        pages = lay_out(self.rendered[-1])
        text = " ".join(page.text for page in pages)
        for section in (
            "شركة الساقي لخدمات الدفع الإلكتروني", "قسم الرقابة والتدقيق الداخلي", self.engagement.get_division_display(),
            "رقم التقرير 4/1/40", "رقم ونوع المهمة", f"{self.engagement.engagement_number} | غير مجدولة في الخطة السنوية",
            "عميل التدقيق جهة", "فترة التقرير من 2026/10/01", "النطاق نطاق التدقيق", "إلى 2026/10/31",
            "المقدمة: نص المقدمة", "إيضاحات:", "الإيضاح الأول", "قصور في التصميم", "سطر بلا ترقيم", "5-10 ليست ترقيماً",
            "جدول مصفوفة تقييم المخاطر", "(الأثر)", "شديد مرتفع متوسط طفيف ضئيل",
            "رقم الملاحظة: 1.1 عنوان الملاحظة: عنوان الملاحظة الأولى درجة الخطر", "نوع الملاحظة: قصور في التشغيل الرقابي عالي",
            "نص الملاحظة: نص الواقع", "الأثر: وصف الأثر", "التوصية: نص التوصية",
            "1.2 عنوان الملاحظة: عنوان الملاحظة الثانية", "نوع الملاحظة: قصور في التصميم الرقابي منخفض جداً",
            "إعداد", "member_auditor", "اعتماد director مدير قسم الرقابة والتدقيق الداخلي",
        ):
            with self.subTest(section):
                self.assertIn(section, text)
        for number, page in enumerate(pages, start=1):
            self.assertIn("محدود التداول", page.text)
            self.assertIn("Internal Audit Report", page.text)
            self.assertIn("شركة الساقي", page.text)
            generated = "".join(box.text for box in page.boxes if type(box).__name__ == "TextBox" and box.element_tag.endswith("::before"))
            self.assertEqual(generated, f"{number}{len(pages)}")
        self.assertNotIn("مسودة", text)
        self.assertNotIn("إعداد:", text)

    def test_scheduled_engagement_is_named(self):
        report = self.draft()
        Engagement.objects.filter(pk=self.engagement.pk).update(is_unscheduled=False, plan_item=self.plan_item())
        text = text_of(self.previewed(report))
        self.assertIn("| مجدولة في الخطة السنوية", text)
        self.assertNotIn("غير مجدولة", text)

    def plan_item(self):
        from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem

        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة", created_by=self.director)
        return PlanItem.objects.create(
            annual_plan=plan, sequence=1, activity_name="نشاط", quarter="q4", linked_entity=self.entity, audit_type="technical",
            audit_method="desk", mandatory_reference=MandatoryReference.objects.first(), planned_hours=10,
            created_by=self.director, updated_by=self.director,
        )

    def test_cause_and_risk_category_not_printed(self):
        row = self.finding()
        report = self.approved_report()
        self.go("report_issue", report)
        printed = self.rendered[-1] + str(self.now(report).approved_content)
        self.assertNotIn(row.cause, printed)
        self.assertNotIn(row.get_risk_category_display(), printed)
        self.assertNotIn("حاضر تجريبي", printed)
        self.assertEqual(self.now(row).cause, row.cause)

    def test_matrix_matches_compute_severity(self):
        table = next(box for page in self.pages(self.draft()) for box in page.of_class("mx"))
        rows = [
            [(re.sub(r"\s+", " ", "".join(t.text for t in cell.descendants() if hasattr(t, "text"))).strip(), cell.element.get("class")) for cell in row.children]
            for group in table.descendants() if type(group).__name__ == "TableRowGroupBox" for row in group.children
        ]
        printed = {row[0][0]: row[1:] for row in rows[2:]}
        self.assertEqual([name for name, _ in rows[1][1:]], [str(label) for label in Impact.labels])
        self.assertEqual(list(printed), [str(label) for label in Likelihood.labels])
        for likelihood in Likelihood:
            expected = [Severity(compute_severity(likelihood, impact)) for impact in Impact]
            self.assertEqual(printed[str(likelihood.label)], [(str(cell.label), f"s-{cell.value}") for cell in expected])

    def test_deputy_approval_prints_deputy_title(self):
        self.go("report_issue", self.approved_report(self.deputy))
        text = lay_out(self.rendered[-1])[-1].text
        self.assertIn("اعتماد deputy معاون مدير قسم الرقابة والتدقيق الداخلي", text)

    def test_header_and_footer_come_from_the_settings(self):
        SystemSettings.objects.create(company_name="شركة أخرى", division_name="قسم آخر", report_footer_text="تذييل آخر")
        report = self.approved_report()
        SystemSettings.objects.update(company_name="غُيّرت", division_name="غُيّر", report_footer_text="غُيّر")
        self.go("report_issue", report)
        text = text_of(self.rendered[-1])
        for part in ("شركة أخرى", "قسم آخر", "تذييل آخر", "مدير قسم آخر"):
            self.assertIn(part, text)
        self.assertNotIn("غُيّر", text)

    def test_form_is_arabic_in_both_languages(self):
        """وثيقة رسمية عربية: لغة واجهة من يعاين أو يعتمد لا تغيّرها."""
        self.finding()
        SystemSettings.objects.all().delete()
        report = self.make_report()
        self.assertEqual(self.previewed(report, "en"), self.previewed(report, "ar"))
        self.as_user(self.director).post(url_in("en", "reports:report_approve", report.pk))
        content = self.now(report).approved_content
        self.assertEqual((content["findings"][0]["severity_label"], content["approver"]["title"]), ("عالي", "مدير قسم الرقابة والتدقيق الداخلي"))

    def test_clarifications_hang_after_their_marker(self):
        pages = self.pages(self.draft())
        hanging = [box.element.get("class") for page in pages for box in page.of_class("i")]
        self.assertEqual(hanging, ["i", "i", "i", "i a", "i a"])

    def test_hostile_title_is_escaped(self):
        hostile = '<img src="file:///etc/passwd"><script>x</script>'
        self.finding(hostile, statement=hostile, effect=hostile, recommendation_summary=hostile)
        self.text("introduction", hostile)
        self.text("clarifications", f"1- {hostile}")
        User.objects.filter(pk=self.member_auditor.pk).update(full_name=hostile)
        Engagement.objects.filter(pk=self.engagement.pk).update(scope=hostile)
        self.entity.name_ar = hostile
        self.entity.save()
        html = self.previewed(self.draft())
        self.assertNotIn("<script", html)
        self.assertNotIn('src="file:///etc', html)
        self.assertGreaterEqual(html.count("&lt;script&gt;"), 9)
        self.assertIn("<script>x</script>", " ".join(page.text for page in lay_out(html)))

    def test_numbers_and_latin_keep_their_order(self):
        self.finding("مخالفة الكتاب 2026-7-12 ونظام SWIFT-MT103", statement="كما في الكتاب 2026-7-12 المؤرخ")
        html = self.previewed(self.draft())
        reader = PdfReader(io.BytesIO(html_to_pdf(html)))
        text = re.sub(r"\s+", "", "".join(page.extract_text() for page in reader.pages))
        self.assertEqual(text.count("2026-7-12"), 2)
        self.assertIn("SWIFT-MT103", text)
        for value in (self.engagement.engagement_number, "2026/10/01", "2026/10/31"):
            self.assertIn(value, text)

    def test_words_print_in_their_typed_order(self):
        """يُقرأ الترتيب من الصفحة: «1,250,000.50» كانت تُطبع «000.50,1,250»، و«report_v2.xlsx» «v2.xlsx_report»."""
        lines, expected = typed_lines()
        self.text("introduction", lines)
        printed = visual_lines(html_to_pdf(self.previewed(self.draft())))
        self.assertEqual(Counter(expected) - Counter(printed), Counter())

    def test_order_holds_at_every_line_break(self):
        """السطر التالي يُخطَّط بلا فتح العزل الذي قبله: «1 250 000.50» كانت تنقسم فتُطبع بقيتها «000.50 250»."""
        report = self.draft()
        finding = self.finding()

        def printed(statement):
            Finding.objects.filter(pk=finding.pk).update(statement=statement)
            return visual_lines(html_to_pdf(self.previewed(report)))

        noise = Counter(printed("نص"))
        for word in (*UNITS, *PHRASES):
            with self.subTest(word):
                assert_whole(self, printed(shifted(word, lead=20)), noise, word)  # الخانة بعرض الصفحة

    def test_every_field_isolates_whole_words(self):
        word = "$1,250,000.50"
        Engagement.objects.filter(pk=self.engagement.pk).update(scope=f"نطاق {word} هنا")
        self.text("introduction", f"مقدمة {word} هنا")
        self.text("clarifications", f"1- إيضاح {word} هنا")
        self.finding(f"عنوان {word} هنا", statement=f"نص {word} هنا", effect=f"أثر {word} هنا", recommendation_summary=f"توصية {word} هنا")
        printed = visual_lines(html_to_pdf(self.previewed(self.draft())))
        self.assertEqual(" ".join(printed).count(word), 7)

    def test_all_preparers_printed(self):
        User.objects.filter(pk=self.member_auditor.pk).update(full_name="المنشئ الأول")
        members = [make_user(f"p{number}", "auditor") for number in range(1, 8)]
        for number, member in enumerate(members):
            User.objects.filter(pk=member.pk).update(full_name=f"المدقق رقم {number} الأول الثاني الثالث")
            member.refresh_from_db()
        for count in (0, 2, 5, 7):
            for number, member in enumerate(members[:count]):
                if not self.engagement.members.filter(user=member).exists():
                    self.join(member, number + 1)
            with self.subTest(preparers=count + 1):
                last = self.pages(self.draft())[-1]
                signature = last.of_class("sg")
                self.assertEqual(len(signature), 1)
                self.assertIn("اعتماد", last.text)
                for name in ("المنشئ الأول", *(member.full_name for member in members[:count])):
                    self.assertIn(name, last.text)
                names = [box for box in last.of_class("pn")]
                self.assertEqual(len(names), count + 1)
                self.assertLessEqual(len({round(box.position_y) for box in names}), (count + 4) // 4)
                self.assertTrue(all(box.position_x >= 0 and box.width > 90 for box in names))  # بلا أعمدة ضيقة

    def test_no_findings(self):
        pages = self.pages(self.draft())
        self.assertIn("لا ملاحظات.", pages[-1].text)
        self.assertIn("إعداد", pages[-1].text)

    def test_draft_watermark(self):
        self.finding()
        report = self.approved_report()
        for page in lay_out(self.previewed(report)):
            self.assertEqual(len(page.of_class("wm")), 1)
        self.go("report_issue", report)
        self.assertNotIn('class="wm"', self.rendered[-1])
        self.assertIn("logo-watermark.png", self.rendered[-1])

    def test_no_system_font_embedded(self):
        self.finding(MIXED, statement=MIXED + "— «اقتباس» [1] 5 > 3 & 100% ", effect="1- أول…\n• ثانٍ", recommendation_summary="A/B @ x_y ٣٤ ٪؟")
        self.assertBundledFontsOnly(self.previewed(self.draft()))

    def assertBundledFontsOnly(self, html):
        content = html_to_pdf(html)
        fonts = set()
        for page in PdfReader(io.BytesIO(content)).pages:
            fonts |= {font.get_object()["/BaseFont"].split("+")[-1] for font in page["/Resources"]["/Font"].values()}
        self.assertTrue(fonts)
        self.assertEqual({name for name in fonts if not name.startswith(("Naskh", "Latin", "Footer", "Symbols"))}, set())
        return fonts

    def test_symbols_print_from_bundled_fonts(self):
        """الرموز الشائعة، ومنها ما يُحوَّل إلى خط الرموز التعبيرية في الخادم إن تُرك (⚡ و✔ بعدها محدِّد شكل)."""
        self.finding(SYMBOLS, statement=SYMBOLS, effect=SYMBOLS, recommendation_summary=SYMBOLS)
        self.text("introduction", SYMBOLS)
        User.objects.filter(pk=self.member_auditor.pk).update(full_name=SYMBOLS)
        html = self.previewed(self.draft())
        self.assertIn("Symbols", self.assertBundledFontsOnly(html))
        text = "".join(page.text for page in lay_out(html))
        for character in SYMBOLS.replace("\ufe0f", ""):
            self.assertGreaterEqual(text.count(character), 6, character)

    def test_uncovered_characters_never_use_a_system_font(self):
        text = UNCOVERED + "".join(pdf_service.WORD_SYMBOLS)
        self.finding(text, statement=text, effect=text, recommendation_summary=text)
        for key in ("introduction", "clarifications"):
            self.text(key, text)
        Engagement.objects.filter(pk=self.engagement.pk).update(scope=text)
        self.engagement.refresh_from_db()
        User.objects.filter(pk=self.member_auditor.pk).update(full_name=text)
        SystemSettings.load()
        SystemSettings.objects.update(company_name=text, division_name=text, report_footer_text=text)
        html = self.previewed(self.draft())
        self.assertBundledFontsOnly(html)
        self.assertGreaterEqual("".join(page.text for page in lay_out(html)).translate(UNSEEN).count("[U+2705]"), 20)

    def test_symbols_font_takes_no_arabic(self):
        arabic = "".join(chr(code) for code in range(0x0621, 0x06D4) if chr(code).isalpha()) + "٠١٢٣٤٥٦٧٨٩ ،؛؟ ﷲ ﷺ لا"
        self.finding(arabic, statement=f"{arabic}\u200cنص", effect="Latin 0123 (نص)")
        self.assertFalse({font for font in self.assertBundledFontsOnly(self.previewed(self.draft())) if font.startswith("Symbols")})

    def test_every_covered_symbol_prints_from_bundled_fonts(self):
        """ما يقبله الفحص يُطبع كله من خطوطنا، بالوزنين."""
        for bold in (False, True):
            symbols = [chr(code) for code in sorted(pdf_service._covered(bold)) if code > 0x2000 and chr(code).isprintable()]
            with self.subTest(bold=bold):
                self.assertGreater(len(symbols), 2000)
                head = re.search(r"<style>.*</style>", self.previewed(self.draft()), re.S)[0]
                tag = "b" if bold else "p"
                self.assertBundledFontsOnly(f"<meta charset=utf-8>{head}<{tag}>{pdf_service._printable(' '.join(symbols))}</{tag}>")

    def test_invisible_characters_print_nothing(self):
        self.finding(f"قبل{INVISIBLE}بعد", statement=f"قبل{INVISIBLE}بعد")
        html = self.previewed(self.draft())
        self.assertBundledFontsOnly(html)
        for character in "\x01\x07\x85\u115f\u3164\ufe0f":
            self.assertNotIn(character, html)

    def test_corrected_copy_is_marked_and_the_original_is_not(self):
        report = self.issued_report()
        self.assertNotIn("نسخة مصحّحة", self.rendered[-1])
        self.corrected(report)
        self.assertIn("4/1/40 — نسخة مصحّحة 2", text_of(self.rendered[-1]))


@with_weasyprint
class LayoutTests(FormTestCase):
    def test_long_finding_repeats_header(self):
        self.finding("ملاحظة طويلة", statement=WORDS * 90)
        self.finding("ملاحظة أخيرة")
        pages = [page.text for page in self.pages(self.draft())]
        holding = [text for text in pages if "انقسام النص" in text]
        self.assertGreaterEqual(len(holding), 2)
        for text in holding:
            self.assertIn("رقم الملاحظة: 1.1 عنوان الملاحظة: ملاحظة طويلة", text)

    def test_long_text_not_lost(self):
        fields = ("statement", "effect", "recommendation_summary")
        for long_field in fields:
            with self.subTest(long_field):
                Finding.objects.all().update(is_deleted=True)
                values = {name: f"{name}-START {WORDS * (45 if name == long_field else 1)}{name}-MIDDLE {WORDS * (45 if name == long_field else 1)}{name}-END" for name in fields}
                self.finding(**values)
                text = " ".join(page.text for page in self.pages(self.draft()))
                for name in fields:
                    for mark in ("START", "MIDDLE", "END"):
                        self.assertEqual(text.count(f"{name}-{mark}"), 1)
                self.assertEqual(text.count("KPI-7"), 45 * 2 + 4)

    def snapshot(self, **finding):
        """محتوى بملاحظة واحدة بلا مرور بالقاعدة، ليُجرَّب كثير من الأطوال."""
        report = self.draft()
        content = pdf_service.build_form_snapshot(report)
        content["findings"] = [{**self.blank, **finding}]
        return report, content

    blank = {"number": "1.1", "title": "عنوان", "type_label": "قصور في التصميم الرقابي", "severity": "low", "severity_label": "منخفض",
             "statement": "نص", "effect": "أثر", "recommendation": "توصية"}

    def test_short_layout_never_splits(self):
        shapes = {
            "أسطر كثيرة": lambda n: {"statement": "\n".join(["سطر"] * n)},
            "فقرات متباعدة": lambda n: {"recommendation": "\n\n".join(["فقرة قصيرة"] * n)},
            "عنوان بطوله الأقصى": lambda n: {"title": (MIXED * 9)[:300], "statement": WORDS * n},
            "مختلط": lambda n: {"statement": MIXED * n, "effect": MIXED * n},
            "أعرض الحروف": lambda n: {"statement": "سسسس صصصص شششش WWWW " * n, "recommendation": "ضضضضضضض " * n},
            "أحرف كبيرة": lambda n: {"effect": "UPPERCASE WORDS HERE " * n, "recommendation": "ONE MORE LINE " * n},
        }
        short = 0
        for name, shape in shapes.items():
            report, content = self.snapshot()
            for size in (*range(2, 18, 3), 20, 40):
                finding = {**self.blank, **shape(size)}
                if pdf_service.is_long(finding):
                    break
                # ليست الأخيرة، فلا يُحجز معها مكان التوقيع
                content["findings"] = [finding, {**self.blank, "number": "1.2"}]
                self.render(report, content)
                with self.subTest(name, size=size):
                    holding = [page for page in lay_out(self.rendered[-1]) if page.of_class("keep") and "1.1" in page.text]
                    self.assertEqual(len(holding), 1)
                    short += 1
            else:
                self.fail(f"{name}: كل الأطوال قصيرة")
        self.assertGreater(short, 10)

    def render(self, report, content):
        pdf_service.render_report_pdf_bytes(report, watermarked=False, snapshot=content)

    def test_signature_stays_with_last_finding(self):
        """كل طول من سطر إلى أكثر من صفحة: التوقيع كامل، ومعه في صفحته شيء من الملاحظة الأخيرة."""
        report, content = self.snapshot()
        content["preparers"] = [f"المدقق رقم {number}" for number in range(8)]
        sizes = [*(("statement", "\n", size) for size in range(1, 46, 4)), *(("recommendation", "\n", size) for size in range(2, 46, 3)),
                 *(("recommendation", " ", size) for size in range(20, 400, 40)), *(("recommendation", ". ", size) for size in range(20, 400, 40))]
        for field, joint, size in sizes:
            content["findings"] = [{**self.blank, "statement": "سطر من الواقع", "recommendation": "سطر التوصية", field: joint.join(["سطر من الواقع"] * size)}]
            self.render(report, content)
            with self.subTest(field, joint=joint, size=size):
                pages = lay_out(self.rendered[-1])
                self.assertEqual(" ".join(page.text for page in pages).count("الواقع"), size + (field != "statement"))
                signed = [page for page in pages if page.of_class("sg")]
                self.assertEqual(len(signed), 1)
                self.assertIn("المدقق رقم 7", signed[0].text)
                self.assertRegex(signed[0].text, "سطر من الواقع|سطر التوصية")

    def test_signature_with_many_long_names_stays_with_the_finding(self):
        """لا حد لعدد المُعدّين: فوق الثمانية يصغر الخط قبل أن ينفرد التوقيع بصفحته."""
        report, content = self.snapshot()
        findings = {"قصيرة": {}, "توصية طويلة": {"recommendation": WORDS * 40}, "بلا ملاحظات": None}
        for count in (9, 10, 12, 16):
            for words in (2, 8, 14, 22):
                names = [f"المدقق{number} " + "الاسم الطويل " * (words // 2) for number in range(count)]
                for name, finding in findings.items():
                    content["preparers"] = names
                    content["findings"] = [] if finding is None else [{**self.blank, **finding}]
                    self.render(report, content)
                    with self.subTest(count=count, words=words, finding=name):
                        signed = [page for page in lay_out(self.rendered[-1]) if page.of_class("sg")]
                        beyond_a_page = (count, words) == (16, 22)  # 16 اسماً من 150 حرفاً: يُقسم بين صفوف الأسماء
                        self.assertEqual(len(signed), 2 if beyond_a_page and finding != {} else 1)
                        text = " ".join(page.text for page in signed) + " "
                        self.assertEqual([text.count(f"المدقق{number} ") for number in range(count)], [1] * count)
                        self.assertRegex(signed[0].text, "رقم الملاحظة|لا ملاحظات")

    def test_up_to_eight_preparers_keep_the_look(self):
        report, content = self.snapshot()
        content["preparers"] = ["الاسم الطويل جداً " * 6] * 8
        self.render(report, content)
        self.assertIn('<div class="sg">', self.rendered[-1])
        self.assertNotIn("font-size", self.rendered[-1].split('<div class="sg">')[1])

    def test_signature_and_width_hold_with_markers(self):
        report, content = self.snapshot()
        content["preparers"] = ["المدقق \u2705\u2705"] * 6
        for joint in ("", " ", "، نص ", "\n"):
            for size in (3, 12, 30, 60, 120, 240):
                text = joint.join(["漢"] * size)
                for shape in ({"statement": text}, {"recommendation": text}, {"effect": text, "recommendation": text}):
                    content["findings"] = [{**self.blank, **shape}]
                    self.render(report, content)
                    pages = lay_out(self.rendered[-1])
                    with self.subTest(joint=joint, size=size, shape=list(shape)):
                        signed = [page for page in pages if page.of_class("sg")]
                        self.assertEqual(len(signed), 1)
                        self.assertIn("رقم الملاحظة", signed[0].text)
                        printed = " ".join(page.text for page in pages).translate(UNSEEN)
                        self.assertEqual(printed.count("[U+6F22]"), size * len(shape))
                        for page in pages:
                            self.assertEqual(page.overflowing(), [])

    def test_signature_and_width_hold_with_unbreakable_units(self):
        """وحدة بأقصى طولها لا تخرج عن أضيق خانة، ولا تزيد الأسطر عن التقدير فينفرد التوقيع."""
        report, content = self.snapshot()
        unit = "USD 888 888 888 888 88.8"
        self.assertEqual(len(unit), UNIT_LENGTH)
        content["preparers"] = [f"المدقق {unit}"] * 4
        content["engagement"].update(scope=f"نطاق {unit}", client=f"جهة {unit}")
        for size in (1, 5, 10, 15, 20, 30, 45, 60, 90):
            text = " ثم ".join([unit] * size)
            for shape in ({"statement": text}, {"recommendation": text}, {"title": f"عنوان {unit}", "effect": text, "recommendation": text}):
                content["findings"] = [{**self.blank, **shape}]
                self.render(report, content)
                pages = lay_out(self.rendered[-1])
                with self.subTest(size=size, shape=list(shape)):
                    signed = [page for page in pages if page.of_class("sg")]
                    self.assertEqual(len(signed), 1)
                    self.assertIn("رقم الملاحظة", signed[0].text)
                    self.assertGreaterEqual(" ".join(page.text for page in pages).count("88.8"), size * len([1 for value in shape.values() if value == text]))
                    for page in pages:
                        self.assertEqual(page.overflowing(), [])

    def test_long_scope_is_printed_below_the_table(self):
        report, content = self.snapshot()
        scope = "نطاق التدقيق يشمل فروعاً كثيرة. " * 90
        content["engagement"]["scope"] = scope
        self.render(report, content)
        pages = lay_out(self.rendered[-1])
        self.assertEqual(sum(len(page.of_class("info")) for page in pages), 1)
        self.assertIn("النطاق مبيّن أسفل الجدول", pages[0].text)
        box = next(box for page in pages for box in page.of_class("scope"))
        self.assertGreater(box.width, pages[0].of_class("info")[0].width * 0.95)
        self.assertEqual(" ".join(page.text for page in pages).count("فروعاً كثيرة"), 90)
        content["engagement"]["scope"] = "نطاق معتاد من سطرين أو ثلاثة. " * 5
        self.render(report, content)
        self.assertNotIn('class="box scope"', self.rendered[-1])
        self.assertNotIn("أسفل الجدول", self.rendered[-1])

    def test_moderate_finding_uses_the_form_layout(self):
        self.assertFalse(pdf_service.is_long({**self.blank, "statement": "كلمة " * 90, "effect": "كلمة " * 25, "recommendation": "كلمة " * 30}))
        self.assertTrue(pdf_service.is_long({**self.blank, "statement": "كلمة " * 400}))
        self.assertTrue(pdf_service.is_long({**self.blank, "statement": "\n" * 40}))


class UnprintableTextTests(FormTestCase):
    """ما لا تغطيه خطوط التقرير يُطبع برقمه ويُنبَّه إليه، ولا يوقف إجراءً: قد لا يملك أحد تعديل نصه بعد إرساله."""

    CHECK, CJK, WORD_BULLET = "\u2705", "漢", "\uf0b7"

    def warned(self, name, report, actor, *expected, lang="ar"):
        response = self.as_user(actor).post(url_in(lang, f"reports:{name}", report.pk), follow=True)
        warnings = [str(message) for message in response.context["messages"] if message.level_tag == "warning"]
        self.assertEqual(len(warnings), 1 if expected else 0, warnings)
        for part in expected:
            self.assertIn(part, warnings[0])
            self.assertContains(response, part)
        return self.now(report)

    def test_locked_texts_go_from_submission_to_correction(self):
        """ملاحظة أُرسلت إلى جهتها ونطاق مهمة قيد التنفيذ: لا يُحرَّران، والتقرير يكتمل بهما."""
        text = f"{self.WORD_BULLET} بند أول {self.CHECK} منجز"
        self.finding(statement=text)
        Finding.objects.update(status=Status.SENT_TO_AUDITEE)
        Engagement.objects.filter(pk=self.engagement.pk).update(scope=text, status=EngagementStatus.IN_PROGRESS)
        self.engagement.refresh_from_db()
        report = self.draft()
        places = ("نص الملاحظة 1.1", "نطاق المهمة", self.CHECK, "U+2705")
        report = self.warned("report_submit_review", report, self.member_auditor, *places)
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        self.go("report_review", report, self.division_head)
        report = self.warned("report_approve", report, self.director, *places)
        self.assertEqual(report.state, ReportState.APPROVED)
        self.assertEqual(report.approved_content["findings"][0]["statement"], text)
        self.assertEqual(report.approved_content["engagement"]["scope"], text)
        self.assertEqual(report.approved_content_sha256, pdf_service.snapshot_sha256(report.approved_content))
        self.go("report_issue", report)
        report = self.now(report)
        self.assertEqual(report.state, ReportState.ISSUED)
        self.assertEqual(report.versions.get().content_sha256, report.approved_content_sha256)
        report = self.corrected(report)
        self.assertEqual(report.versions.get(version_no=2).content_sha256, report.approved_content_sha256)
        for html in self.rendered[-2:]:
            printed = text_of(html).translate(UNSEEN)
            self.assertEqual(printed.count("• بند أول [U+2705] منجز"), 2)
            self.assertNotIn(self.WORD_BULLET, html)
            self.assertNotIn(self.CHECK, html)
        self.assertEqual(Finding.objects.get().statement, text)
        self.assertFalse(self.events("report_issue_blocked").exists())

    def test_mapped_symbols_give_no_warning(self):
        text = "".join(pdf_service.WORD_SYMBOLS)
        self.assertLessEqual(set("\uf0b7\uf0a7\uf0d8\uf0fc\uf0a8\uf076"), set(text))
        for bold in (False, True):
            self.assertLessEqual(set(map(ord, pdf_service.WORD_SYMBOLS.values())), pdf_service._covered(bold))
        self.finding(text, statement=text + SYMBOLS + INVISIBLE)
        report = self.warned("report_submit_review", self.draft(), self.member_auditor)
        self.go("report_review", report, self.division_head)
        self.assertEqual(self.warned("report_approve", report, self.director).state, ReportState.APPROVED)

    def test_warning_in_english(self):
        self.finding(self.CJK)
        self.warned("report_submit_review", self.draft(), self.member_auditor, "U+6F22", "the title of finding 1.1", lang="en")

    def test_every_printed_text_is_marked_and_named(self):
        self.finding()
        clean = pdf_service.build_form_snapshot(self.make_report())
        report = self.draft()
        self.assertIsNone(pdf_service.print_warning(clean))
        places = {
            ("header", "company"): "اسم الشركة", ("header", "department"): "اسم القسم", ("header", "division"): "الشعبة", ("footer",): "تذييل",
            ("engagement", "client"): "عميل التدقيق", ("engagement", "scope"): "نطاق", ("texts", "introduction"): "المقدمة",
            ("texts", "clarifications"): "الإيضاحات", ("findings", 0, "title"): "عنوان الملاحظة 1.1", ("findings", 0, "type_label"): "1.1",
            ("findings", 0, "severity_label"): "خطر الملاحظة 1.1",
            ("findings", 0, "statement"): "نص الملاحظة 1.1", ("findings", 0, "effect"): "أثر الملاحظة 1.1",
            ("findings", 0, "recommendation"): "توصية الملاحظة 1.1", ("preparers", 0): "اسم المُعدّ", ("approver", "name"): "اسم المعتمد",
            ("approver", "title"): "منصب المعتمد",
        }
        for path, place in places.items():
            with self.subTest(path):
                content = copy.deepcopy(clean)
                parent = content
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = f"نص {self.CHECK}"
                self.assertIn(place, pdf_service.print_warning(content))
                pdf_service.render_report_pdf_bytes(report, snapshot=content)
                self.assertIn("U+2705", self.rendered[-1])
                self.assertNotIn(self.CHECK, self.rendered[-1])
        content = copy.deepcopy(clean)
        content["engagement"]["title_ar"] = self.CHECK  # لا يُطبع
        self.assertIsNone(pdf_service.print_warning(content))

    def test_warning_names_every_character_and_place(self):
        clean = pdf_service.build_form_snapshot(self.make_report())
        characters = [chr(code) for code in range(0x6F22, 0x6F2C)]
        warning = pdf_service.print_warning(
            {**clean, "footer": "".join(characters) * 2, "engagement": {**clean["engagement"], "scope": self.CHECK * 3}}
        )
        for character in characters:
            self.assertEqual(warning.count(f"U+{ord(character):04X}"), 1)
        self.assertEqual(warning.count("U+2705"), 1)
        self.assertIn("تذييل", warning)

    def test_approver_name_is_named_at_approval(self):
        User.objects.filter(pk=self.director.pk).update(full_name=f"مدير {self.CJK}")
        report = self.warned("report_approve", self.make_report(), self.director, "U+6F22", "اسم المعتمد")
        self.assertEqual(report.state, ReportState.APPROVED)

    def test_bold_text_is_checked_against_the_bold_font(self):
        only_regular = chr(min(pdf_service._covered(False) - pdf_service._covered(True)))
        report = self.draft()
        clean = pdf_service.build_form_snapshot(report)
        self.assertIsNone(pdf_service.print_warning({**clean, "engagement": {**clean["engagement"], "scope": only_regular}}))
        bold = {**clean, "preparers": [only_regular]}
        self.assertIsNotNone(pdf_service.print_warning(bold))
        pdf_service.render_report_pdf_bytes(report, snapshot=bold)
        self.assertNotIn(only_regular, self.rendered[-1])

    def test_marker_per_visible_character(self):
        for text, printed in {
            "\u2705\ufe0f": "[U+2705]",
            "\U0001f468\u200d\U0001f469\u200d\U0001f467": "[U+1F468][U+1F469][U+1F467]",
            "\U0001f44d\U0001f3fd": "[U+1F44D]",
            "\U0001f468\U0001f3fd\u200d\U0001f680 نص": "[U+1F468][U+1F680] نص",
            "✌\ufe0f\U0001f3fd": "✌",
            "\U0001f3fd": "[U+1F3FD]",
            "أ\U0001f3fd": "أ[U+1F3FD]",
            "1\ufe0f\u20e3": "1[U+20E3]",
            "\uf0b7\tبند": "•\tبند",
            "\ue000": "[U+E000]",
            "\u0378": "[U+0378]",
            "\U0001f680\u200dب": "[U+1F680]ب",
            "ب\u200d": "ب\u200d",
            "سطر\x0bسطر": "سطر سطر",
        }.items():
            with self.subTest(ascii(text)):
                result = pdf_service._printable(pdf_service._with_markers(text, False)[0])
                self.assertEqual(result.translate(UNSEEN), printed)

    def test_later_change_of_the_table_does_not_stop_an_approved_report(self):
        self.finding(statement=self.WORD_BULLET)
        report = self.approved_report()
        with mock.patch.dict(pdf_service.WORD_SYMBOLS, clear=True):
            self.go("report_issue", report)
            self.assertEqual(self.now(report).state, ReportState.ISSUED)
            self.assertIn("U+F0B7", self.rendered[-1])
            self.corrected(report)

    def test_preview_shows_the_marker(self):
        self.finding(statement=self.CHECK)
        html = self.previewed(self.draft())
        self.assertForm(html)
        self.assertIn("U+2705", html)

    def test_other_families_are_not_touched(self):
        self.finding(statement=self.CHECK, effect="1,250.50 و4/1/40")
        report = self.legacy(**{name: REPORT_DETAILS[name] for name in NO_MEETING})
        self.go("report_issue", report)
        self.assertEqual(self.now(report).state, ReportState.ISSUED)
        self.assertIn(self.CHECK, self.rendered[-1])
        self.assertIn("1,250.50 و4/1/40", self.rendered[-1])
        self.assertNotIn("\u2066", self.rendered[-1])


class RenderingChoiceTests(FormTestCase):
    """جدول الاختيار: لكل حالة قالبها ومحتواها."""

    def edited(self):
        Finding.objects.update(title_ar="عنوان بعد التعديل")

    def old_without_snapshot(self, **fields):
        return self.make_report(ReportState.APPROVED, **NO_PERIOD, **fields)

    def test_each_row_of_the_rendering_table(self):
        self.finding()
        with self.subTest("معتمد قبل الترقية بلقطة، ثم تصحيحه مرتين"):
            report = self.legacy(**{name: REPORT_DETAILS[name] for name in NO_MEETING})
            self.edited()
            self.go("report_issue", report)
            self.assertOld(self.rendered[-1])
            self.assertIn("عنوان الملاحظة الأولى", self.rendered[-1])
            for version_no in (2, 3):
                self.corrected(report)
                self.assertOld(self.rendered[-1])
                self.assertIn("عنوان بعد التعديل", self.rendered[-1])
                self.assertEqual(report.versions.count(), version_no)
            self.assertEqual(self.now(report).official_reference, "4/1/40")
        with self.subTest("معتمد قبل الترقية بلا لقطة"):
            report = self.old_without_snapshot()
            self.go("report_issue", report)
            self.assertOld(self.rendered[-1])
            self.assertIn("عنوان بعد التعديل", self.rendered[-1])
            self.assertEqual(self.events("report_issued").get(object_id=str(report.pk)).detail["content_frozen_at"], "issue")
        with self.subTest("صدر قبل السجل: تصحيحه بلا قيد جديد"):
            report = self.make_report(ReportState.ISSUED, **NO_PERIOD, **NO_MEETING)
            before = (Entry.objects.count(), self.last_number())
            self.corrected(report)
            self.corrected(report)
            self.assertOld(self.rendered[-1])
            self.assertEqual((Entry.objects.count(), self.last_number(), self.now(report).official_reference), (*before, ""))
        with self.subTest("اعتماد جديد ثم إصداره ثم تصحيحه"):
            Finding.objects.update(title_ar="عنوان الملاحظة الأولى")
            report = self.approved_report()
            self.edited()
            self.go("report_issue", report)
            self.assertForm(self.rendered[-1])
            self.assertIn("عنوان الملاحظة الأولى", self.rendered[-1])
            self.assertEqual(report.versions.get().content_sha256, report.approved_content_sha256)
            self.text("introduction", "مقدمة أحدث")
            self.corrected(report)
            self.assertForm(self.rendered[-1])
            for current in ("عنوان بعد التعديل", "مقدمة أحدث"):
                self.assertIn(current, self.rendered[-1])
        with self.subTest("السنوي بقالبه المستقل"):
            report = self.make_report(ReportState.APPROVED, report_type=ReportType.ANNUAL_INTERNAL_AUDIT, engagement=None)
            with mock.patch("apps.reports.pdf.render_to_string", side_effect=pdf_service.render_to_string) as render:
                self.go("report_issue", report)
            self.assertEqual(render.call_args.args[0], "reports/annual_internal_audit_pdf.html")
            self.assertEqual((self.now(report).state, self.now(report).template_family), (ReportState.ISSUED, ""))
        for state in (ReportState.DRAFT, ReportState.UNDER_REVIEW):
            with self.subTest(f"معاينة {state}"):
                html = self.previewed(self.make_report(state))
                self.assertForm(html)
                self.assertIn('class="wm"', html)
                self.assertIn("رقم التقرير —", text_of(html))
        with self.subTest("معاينة معتمد قبل الترقية"):
            self.assertOld(self.previewed(self.old_without_snapshot()))

    def test_annual_approval_keeps_the_old_schema(self):
        report = self.make_report(report_type=ReportType.ANNUAL_INTERNAL_AUDIT, engagement=None)
        with mock.patch.object(PeriodicReport, "opinion_missing", return_value=None):
            self.go("report_approve", report)
        report = self.now(report)
        self.assertEqual((report.state, report.template_family, report.approved_content["schema"]), (ReportState.APPROVED, "", 1))

    @with_weasyprint
    def test_preview_of_incomplete_draft(self):
        report = self.draft(**NO_PERIOD, **NO_MEETING)
        ReportTextVersion.objects.all().delete()
        Engagement.objects.filter(pk=self.engagement.pk).update(scope="")
        text = " ".join(page.text for page in self.pages(report))
        for blank in ("رقم التقرير —", "النطاق —", "من —", "إلى —", "المقدمة: —", "إيضاحات: —", "اعتماد —"):
            self.assertIn(blank, text)
        self.assertNotIn("رقم داخلي", text)
        PeriodicReport.objects.filter(pk=report.pk).update(engagement=None)  # حُذفت مهمته
        self.assertIn("عميل التدقيق —", " ".join(page.text for page in self.pages(report)))

    def test_preview_after_return_uses_current_team(self):
        self.finding()
        self.join(self.preparer)
        report = self.submit(self.draft())
        self.leave(self.preparer)
        self.assertIn(">preparer<", self.previewed(report))  # المثبَّتون عند الإرسال
        report = self.send_back(report)
        self.join(self.other_auditor)
        stable = (PeriodicReport, ReportPreparer, Finding)
        before = [list(model.objects.order_by("pk").values()) for model in stable]
        html = self.previewed(report)
        self.assertIn(">\u2066other_auditor\u2069<", html)
        self.assertNotIn(">preparer<", html)
        self.assertEqual([list(model.objects.order_by("pk").values()) for model in stable], before)
        event = self.events("report_pdf_viewed").latest("created_at")
        self.assertEqual((event.object_id, event.detail["source"]), (str(report.pk), "preview"))

    def test_family_fixed_at_approval_and_kept_by_correction(self):
        report = self.make_report()
        self.assertEqual(report.template_family, "")
        report = self.issued_report()
        self.assertEqual(report.template_family, "v2")
        report = self.corrected(report)
        self.assertEqual(report.template_family, "v2")
        for value in ("legacy", ""):
            changed = self.now(report)
            changed.template_family = value
            with self.assertRaises(ValidationError):
                changed.save()
        for state in (ReportState.DRAFT, ReportState.UNDER_REVIEW, ReportState.APPROVED):
            changed = self.make_report(state)
            changed.template_family = "legacy" if changed.template_family != "legacy" else "v2"
            with self.subTest(state=state), self.assertRaises(ValidationError):
                changed.save()
        approving = self.make_report()
        approving.state, approving.approved_by, approving.template_family = ReportState.APPROVED, self.director, "legacy"
        with self.assertRaises(ValidationError):
            approving.save()
        with self.assertRaises(ValidationError):
            PeriodicReport(
                report_type=ReportType.ENGAGEMENT_RESULTS, engagement=self.engagement, period_year=2026, report_number=999,
                created_by=self.member_auditor, template_family="v2",
            ).save()
        unknown = self.draft()
        unknown.pk, unknown.report_number, unknown.template_family = None, 999, "v3"
        with self.assertRaisesRegex(IntegrityError, "report_template_family_is_known"), transaction.atomic():
            PeriodicReport.objects.bulk_create([unknown])

    @on_postgres
    def test_direct_update_of_the_family_is_blocked(self):
        for report, value in (
            (self.issued_report(), "legacy"), (self.approved_report(), ""), (self.old_without_snapshot(), "v2"),
            (self.draft(), "v2"), (self.make_report(), "legacy"),
        ):
            with self.subTest(state=report.state, value=value), transaction.atomic(), self.assertRaisesRegex(DatabaseError, "template family"):
                PeriodicReport.objects.filter(pk=report.pk).update(template_family=value)

    def test_matrix_change_does_not_alter_old_snapshot(self):
        report = self.approved_report()
        changed = {likelihood: {impact: Severity.CRITICAL for impact in Impact} for likelihood in Likelihood}
        with mock.patch.dict(RISK_SEVERITY_MATRIX, changed):
            self.go("report_issue", report)
            self.assertEqual(self.rendered[-1].count('class="s-critical"'), 3)
            self.corrected(report)
            self.assertEqual(self.rendered[-1].count('class="s-critical"'), 25)
        self.assertEqual(report.approved_content["app_version"], settings.APP_VERSION)


class SignatureTests(FormTestCase):
    def test_correction_keeps_signatures(self):
        self.finding()
        self.join(self.preparer, 1)
        report = self.submit(self.draft())
        self.post("report_review", report, self.division_head)
        self.post("report_approve", report, self.deputy)
        self.go("report_issue", report)
        first = self.rendered[-1]
        signature = first[first.index('<div class="sg">'):]
        self.assertIn(">preparer<", signature)
        User.objects.filter(pk=self.deputy.pk).update(full_name="اسم جديد", head_title="director", is_active=False)
        User.objects.filter(pk=self.preparer.pk).update(full_name="مدقق تغيّر اسمه")
        self.leave(self.preparer)
        self.join(self.other_auditor)
        Finding.objects.update(title_ar="عنوان مصوَّب")
        self.corrected(self.now(report))
        second = self.rendered[-1]
        self.assertEqual(second[second.index('<div class="sg">'):], signature)
        self.assertIn("عنوان مصوَّب", second)
        self.assertIn("2026/10/01", second)


class FrozenSnapshotTests(FormTestCase):
    """المعتمد بالقالب الجديد لا يصدر ولا يُصحَّح إلا من لقطة سليمة من مخطط قالبه."""

    def broken(self, state):
        """{السبب المسجَّل: تقرير اختلت لقطته بعد اعتماده بالقالب الجديد}."""
        make = self.approved_report if state == ReportState.APPROVED else self.issued_report
        missing, mismatch, schema = make(), make(), make()
        self.tamper(missing, approved_content=None, approved_content_sha256="")
        self.tamper(mismatch, approved_content={**mismatch.approved_content, "findings": [{}]})
        self.with_snapshot(schema, schema=1)
        return {
            "approved_content_missing": self.now(missing), "approved_content_mismatch": self.now(mismatch),
            "approved_content_schema_mismatch": self.now(schema),
        }

    def assertAllBlocked(self, name, state, reasons):
        for reason, report in self.broken(state).items():
            if reason in reasons:
                with self.subTest(reason):
                    self.assertBlockedFor(name, report, reason)

    def test_v2_issue_refused_without_approval_snapshot(self):
        self.assertAllBlocked("report_issue", ReportState.APPROVED, {"approved_content_missing", "approved_content_mismatch"})

    def test_snapshot_schema_and_family_mismatch_refused(self):
        self.assertAllBlocked("report_issue", ReportState.APPROVED, {"approved_content_schema_mismatch"})
        self.assertAllBlocked("report_correct", ReportState.ISSUED, {"approved_content_schema_mismatch"})
        old = self.legacy(**{name: REPORT_DETAILS[name] for name in NO_MEETING})
        with self.subTest("لقطة جديدة لتقرير قديم"):
            self.assertBlockedFor("report_issue", self.with_snapshot(old, schema=2), "approved_content_schema_mismatch")
        with self.subTest("معتمد بلا عائلة لا يُخمَّن له قالب"):
            report = self.approved_report()
            self.tamper(report, template_family="", approved_content=None)
            self.assertBlockedFor("report_issue", self.now(report), "approved_content_missing")

    def test_correction_refused_on_approval_snapshot_hash_mismatch(self):
        self.assertAllBlocked("report_correct", ReportState.ISSUED, {"approved_content_mismatch"})

    def test_v2_correction_refused_without_approval_snapshot(self):
        self.assertAllBlocked("report_correct", ReportState.ISSUED, {"approved_content_missing"})

    def test_refusal_is_explained_in_both_languages(self):
        issue, correct = self.broken(ReportState.APPROVED), self.broken(ReportState.ISSUED)
        for lang, stopped in (("ar", {"report_issue": "أُوقف الإصدار", "report_correct": "أُوقف التصحيح"}), ("en", {"report_issue": "Issuing was stopped", "report_correct": "The correction was stopped"})):
            for name, reports in (("report_issue", issue), ("report_correct", correct)):
                for reason, report in reports.items():
                    with self.subTest(lang=lang, action=name, reason=reason):
                        response = self.as_user(self.director).post(url_in(lang, f"reports:{name}", report.pk), {"reason": "تصويب"}, follow=True)
                        self.assertIn(stopped[name], self.messages(response))

    def test_preview_of_a_broken_snapshot_is_refused_not_rebuilt(self):
        for reason, report in self.broken(ReportState.APPROVED).items():
            with self.subTest(reason):
                before = len(self.rendered)
                self.assertIn("لا يمكن عرضه", self.messages(self.preview(report)))
                self.assertEqual(len(self.rendered), before)


@with_weasyprint
class AssetTests(SimpleTestCase):
    def test_fetcher_refuses_other_directories(self):
        fetcher = pdf_service.pdf_url_fetcher()
        assets, fonts = settings.PDF_ASSETS_DIR.as_uri(), settings.PDF_FONTS_DIR.as_uri()
        for url in (f"{assets}/logo.png", f"{assets}/logo-watermark.png", f"{fonts}/tajawal-latin-400.woff2", f"{fonts}/tajawal-latin-700.woff2"):
            with self.subTest(url):
                fetcher(url).close()
        for url in (
            f"{assets}/../../config/settings.py", f"{assets}/%2e%2e/Dockerfile.proxy", f"{assets}/../nginx.conf", f"{assets}/", f"{assets}-other/logo.png",
            (settings.BASE_DIR / "static/img/logo-full.png").as_uri(), "file:///etc/passwd", "file://host/etc/passwd",
            "http://127.0.0.1/logo.png", "https://example.invalid/logo.png",
        ):
            with self.subTest(url), self.assertRaises(ValueError):
                fetcher(url)

    def test_link_out_of_the_assets_directory_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "logo.png").symlink_to("/etc/hostname")
            with override_settings(PDF_ASSETS_DIR=Path(directory)), self.assertRaises(ValueError):
                pdf_service.pdf_url_fetcher()((Path(directory) / "logo.png").as_uri())

    def test_images_carry_no_metadata(self):
        found = sorted(path.name for path in settings.PDF_ASSETS_DIR.iterdir())
        self.assertEqual(found, ["logo-watermark.png", "logo.png"])
        for name in found:
            with self.subTest(name), Image.open(settings.PDF_ASSETS_DIR / name) as image:
                image.load()
                self.assertEqual((image.format, image.mode, image.info), ("PNG", "RGBA", {}))
                corners = [image.getpixel((x, y))[3] for x in (0, image.width - 1) for y in (0, image.height - 1)]
                self.assertEqual(corners, [0, 0, 0, 0])

    def test_docker_image_holds_the_assets(self):
        """الصورة تنسخ المستودع كله، فلا يستثني `.dockerignore` ما يلزم الطباعة."""
        self.assertIn("COPY . /app", (settings.BASE_DIR / "Dockerfile").read_text())
        ignored = (settings.BASE_DIR / ".dockerignore").read_text().split()
        for pattern in ("deploy", "templates_pdf", "*.png", "*.woff2", "*.ttf"):
            self.assertFalse([line for line in ignored if line.strip("/").startswith(pattern)], pattern)


class FamilyMigrationTests(TransactionTestCase):
    def test_migration_keeps_issued_files_hashes_and_numbers(self):
        """من 0.27.0 بمحفِّزاته مفعّلة: يُكتب «legacy» لما اعتُمد وحده، ولا يُمس غيره."""
        def migrate(name):
            MigrationExecutor(connection).migrate([("reports", name)])

        self.addCleanup(lambda: MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        overridden = override_settings(MEDIA_ROOT=media.name)
        overridden.enable()
        self.addCleanup(overridden.disable)
        head, creator = make_user("head", "head"), make_user("creator", "auditor")
        migrate("0013_report_preparers_protection")
        Old = MigrationExecutor(connection).loader.project_state([("reports", "0013_report_preparers_protection")]).apps.get_model("reports", "PeriodicReport")
        expected, number = {}, 0
        for report_type in (ReportType.ENGAGEMENT_RESULTS, ReportType.ANNUAL_INTERNAL_AUDIT, ReportType.QUARTERLY):
            for state in ReportState.values:
                number += 1
                content = {"schema": 1, "n": number}
                fixed = state not in (ReportState.DRAFT, ReportState.UNDER_REVIEW)
                row = Old.objects.create(
                    report_type=report_type, period_year=2026, report_number=number, state=state, created_by_id=creator.pk,
                    **({"approved_by_id": head.pk, "approved_issuer": 1, "approved_content": content, "approved_content_sha256": "a" * 64} if fixed else {}),
                    **({"official_reference": f"4/1/{number}", "official_dated_on": REPORT_DETAILS["covers_to"]} if fixed and state != ReportState.APPROVED else {}),
                )
                expected[row.pk] = "legacy" if fixed and report_type == ReportType.ENGAGEMENT_RESULTS else ""
                if row.official_reference:
                    version = ReportVersion(report_id=row.pk, version_no=1, created_by=head, content_sha256="b" * 64)
                    version.file.save("v1.pdf", ContentFile(b"%PDF " + str(number).encode()), save=False)
                    ReportVersion.objects.bulk_create([version])
        columns = [field.attname for field in Old._meta.concrete_fields]
        files = lambda: {path.name: path.read_bytes() for path in Path(media.name).rglob("*.pdf")}  # noqa: E731
        rows = lambda: (list(PeriodicReport.objects.order_by("pk").values(*columns)), list(ReportVersion.objects.order_by("pk").values()), files())  # noqa: E731
        before = rows()
        for _round in range(2):  # إلى الأمام، ثم رجوعاً وإلى الأمام
            migrate("0014_report_template_family")
            self.assertEqual(dict(PeriodicReport.objects.values_list("pk", "template_family")), expected)
            self.assertEqual(rows(), before)
            migrate("0013_report_preparers_protection")
        self.assertEqual(rows(), before)

    def test_trigger_step_runs_on_postgresql_only_and_keeps_what_was_protected(self):
        migration = importlib.import_module("apps.reports.migrations.0014_report_template_family")
        older = importlib.import_module("apps.reports.migrations.0009_official_reference_trigger")
        editor = SimpleNamespace(connection=SimpleNamespace(vendor="sqlite"), execute=self.fail)
        migration.protect_family(None, editor)
        migration.restore_previous_function(None, editor)
        lines = [line.strip() for line in migration.FUNCTION_SQL.splitlines()]
        for line in older.FUNCTION_SQL.splitlines():
            self.assertIn(line.strip(), lines)


@on_postgres
class ConcurrentCorrectionTests(SerializedReportTestCase):
    def test_two_corrections_get_distinct_versions(self):
        open_register()
        report = self.make_report(1)
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media), mock.patch(
            "apps.reports.pdf.html_to_pdf", side_effect=lambda html: b"%PDF" + html.encode()
        ):
            self.submitting(report)()
            self.call(report_views.report_review, self.supervisor, report.pk)
            self.call(report_views.report_approve, self.director, report.pk)
            self.call(report_views.report_issue, self.director, report.pk)
            correct = lambda: self.call(report_views.report_correct, self.director, report.pk, reason="تصويب")  # noqa: E731
            self.assertEqual(race(correct, correct), ["ok", "ok"])
        self.assertEqual(sorted(report.versions.values_list("version_no", flat=True)), [1, 2, 3])
        self.assertEqual(AuditEvent.objects.filter(event_code="report_corrected").count(), 2)
