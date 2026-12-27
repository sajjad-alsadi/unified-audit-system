"""الورقة الرسمية وتوليد PDF الكتاب (docs/specs/correspondence.md §7.1 و§7.5). قالبها مستقل عن قوالب التقارير."""
import base64
import logging
from dataclasses import dataclass
from datetime import date
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.utils.translation import gettext as _

logger = logging.getLogger(__name__)

TEMPLATE = "correspondence/letter_pdf.html"
PAPER = Path(__file__).parent / "letterhead" / "paper.png"
PAPER_SIZE = (2480, 3508)  # A4 بدقة 300 نقطة في البوصة
FONTS = (
    "NotoNaskhArabic-Regular.ttf",
    "NotoNaskhArabic-Bold.ttf",
    "tajawal-latin-400.woff2",
    "tajawal-latin-700.woff2",
    "DejaVuSans.ttf",
    "DejaVuSans-Bold.ttf",
)


class LetterPdfError(Exception):
    """تعذّر توليد الكتاب أو كشف السجل. أصل الخطأ في `__cause__` وفي سجل الخادم، ولا يُعرض للمستخدم."""


@dataclass(frozen=True)
class LetterContent:
    """ما يُطبع على الورقة، نصوصاً خاماً: التهريب هنا. كل سطر غير فارغ من `body` فقرة."""

    addressee: str
    subject: str
    body: str
    signatory_name: str
    signatory_title: str
    reference: str = ""
    dated_on: date | None = None


def _checked_paper() -> bytes:
    from PIL import Image

    data = PAPER.read_bytes()
    with Image.open(BytesIO(data), formats=["PNG"]) as image:
        image.verify()
    with Image.open(BytesIO(data), formats=["PNG"]) as image:
        image.load()
        if image.size != PAPER_SIZE:
            raise ValueError(f"unexpected letter paper size: {image.size}")
    return data


def _check_fonts():
    from fontTools.ttLib import TTFont

    for name in FONTS:
        with TTFont(settings.PDF_FONTS_DIR / name, lazy=True, checkChecksums=2) as font:
            for tag in font.reader.keys():
                font.reader[tag]  # القراءة تفحص مجموع الجدول


def is_blank(text) -> bool:
    """لا يُطبع منه شيء: فارغ، أو كله فراغات ومحارف لا تُرى."""
    from apps.reports import pdf

    return all(map(pdf.prints_nothing, text))


def render_on_paper(template, context) -> bytes:
    """PDF من قالب على الورقة الرسمية وبخطوطها."""
    from apps.reports import pdf

    # المولّد يتجاهل المورد المفقود أو التالف بصمت، فتخرج ورقة بلا ترويسة أو بخط آخر
    paper = _checked_paper()
    _check_fonts()
    html = render_to_string(
        template, {**context, "paper": base64.b64encode(paper).decode(), "font_dir": settings.PDF_FONTS_DIR.as_uri()}
    )
    return pdf.html_to_pdf(html)


def _render(content: LetterContent, draft: bool) -> bytes:
    from apps.reports import pdf  # هنا لا في الأعلى: وحدة التقارير تستورد `services` من البريد

    lines = (pdf.printable_text(line) for line in content.body.splitlines())
    return render_on_paper(
        TEMPLATE,
        {
            "addressee": pdf.printable_text(content.addressee, bold=True),
            "subject": pdf.printable_text(content.subject, bold=True),
            "paragraphs": [line for line in lines if not is_blank(line)],
            "signatory_name": pdf.printable_text(content.signatory_name, bold=True),
            "signatory_title": pdf.printable_text(content.signatory_title, bold=True),
            "reference": pdf.printable_text(content.reference),
            "dated_on": f"{content.dated_on:%Y/%m/%d}" if content.dated_on else "",
            "draft": draft,
        },
    )


def print_warning(content: LetterContent) -> str | None:
    """تنبيه بكل رمز لا تغطيه خطوط الكتاب وموضعه، أو None. لا يوقف إجراءً."""
    from apps.reports import pdf

    # الوزن كما في `_render`
    places = pdf.unprintable_places([
        (_("إلى"), content.addressee, True),
        (_("الموضوع"), content.subject, True),
        (_("النص"), content.body, False),
        (_("اسم الموقّع"), content.signatory_name, True),
        (_("منصب الموقّع"), content.signatory_title, True),
    ])
    return _("رموز لا تغطيها خطوط الكتاب يُطبع رقم كل منها بدل شكله — %(places)s.") % {"places": places} if places else None


def render_letter_pdf(content: LetterContent, *, draft: bool) -> bytes:
    """ملف PDF للكتاب على ورقته الرسمية، بعلامة «مسودة» إن كان `draft`. كل خطأ يصل `LetterPdfError`."""
    try:
        return _render(content, draft)
    except Exception as exc:
        logger.exception("letter PDF generation failed")
        raise LetterPdfError("letter PDF generation failed") from exc
