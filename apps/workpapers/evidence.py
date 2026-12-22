import hashlib
import html
import io
import re
import unicodedata
import zipfile
import zlib

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from apps.core.parsing import normalize_digits

MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024

ALLOWED_EXTENSIONS = {
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".docx",
    ".xlsx",
    ".txt",
    ".csv",
}

MAGIC_SIGNATURES = {
    ".pdf": b"%PDF",
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".docx": b"PK\x03\x04",
    ".xlsx": b"PK\x03\x04",
}

TEXT_EXTENSIONS = {".txt", ".csv"}
PDF_EXTENSION = ".pdf"
OOXML_EXTENSIONS = {".docx", ".xlsx"}
OOXML_XML_EXTENSION = ".xml"
OOXML_MAX_PART_BYTES = 16 * 1024 * 1024
OOXML_MAX_TOTAL_BYTES = 64 * 1024 * 1024
# ن-40: سقف صفحات PDF يمنع ملفاً بآلاف الصفحات من حجز العامل أثناء المسح؛ ما يتجاوزه يُرفض.
PDF_MAX_PAGES = 1000
# ن-40: نوع المحتوى عند التنزيل يُشتق من الامتداد المسموح لا مما أرسله المتصفح عند الرفع.
EXTENSION_CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".txt": "text/plain",
    ".csv": "text/csv",
}
TEXT_DECODE_ENCODINGS = ("utf-8-sig", "cp1256", "latin-1")
UTF_16_BOMS = (b"\xff\xfe", b"\xfe\xff")
XML_TAG_RE = re.compile(r"<[^>]*>")
XML_ATTR_VALUE_RE = re.compile(r"""=\s*("[^"]*"|'[^']*')""")
XML_DECL_ENCODING_RE = re.compile(rb"""<\?xml[^>]*encoding=["']([A-Za-z0-9._-]+)["']""")
XML_SPACE_RE = re.compile(r" +")

# ع-09 (PRD B11): يُكشف رقم البطاقة بعد تحويل كل الأرقام (الهندية والفارسية وكاملة العرض) إلى ASCII،
# وتقسيم النص إلى مجموعات أرقام متصلة، ثم فحص Luhn على كل تجميع متتالٍ من المجموعات الكاملة طوله 13–19
# رقماً تفصل بين مجموعاته فواصل شائعة فقط. لا تُدمج المجموعات في متتالية واحدة جشعة، فلا يُخفي رقمٌ
# مجاورٌ (أو بطاقة ثانية في السطر التالي) البطاقةَ الأولى.
PAN_MIN_DIGITS = 13
PAN_MAX_DIGITS = 19
DIGIT_GROUP_RE = re.compile(r"[0-9]+")
# فواصل تُقبل بين مجموعات رقم واحد: المسافات (ومنها غير المنكسرة والرفيعة)، الأسطر، الشرطة، النقطة، الشرطة المائلة،
# ومحارف التنسيق غير المرئية (عرض صفري وعلامات الاتجاه) التي قد تُحشر داخل الرقم في النصوص العربية.
PAN_SEPARATOR_CHARS = (
    " \t\r\n\u00a0\u2007\u2009\u202f\u3000"
    "-./\u2010\u2011\u2012\u2013\u2212"
    "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u061c"
)
PAN_MAX_GAP_CHARS = 4
PAN_GAP_RE = re.compile("[" + re.escape(PAN_SEPARATOR_CHARS) + "]{1,%d}" % PAN_MAX_GAP_CHARS)


def _ascii_digits(text):
    """يحوّل كل رقم عشري يونيكود إلى نظيره اللاتيني محرفاً بمحرف (المواضع لا تتغير)."""
    text = normalize_digits(text)
    if text.isascii():
        return text
    return "".join(
        str(unicodedata.decimal(character)) if not character.isascii() and character.isdecimal() else character
        for character in text
    )


def luhn_valid(digits):
    total = 0
    parity = len(digits) % 2
    for index, character in enumerate(digits):
        value = ord(character) - 48
        if index % 2 == parity:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _pan_candidates(text):
    """يولّد (بداية، نهاية، أرقام، عدد المجموعات) لكل تجميع متتالٍ من مجموعات الأرقام طوله 13–19."""
    normalized = _ascii_digits(text)
    groups = [(match.start(), match.end(), match.group()) for match in DIGIT_GROUP_RE.finditer(normalized)]
    for first in range(len(groups)):
        digits = ""
        for last in range(first, len(groups)):
            if last > first:
                gap = normalized[groups[last - 1][1]:groups[last][0]]
                if not PAN_GAP_RE.fullmatch(gap):
                    break
            digits += groups[last][2]
            if len(digits) > PAN_MAX_DIGITS:
                break
            if len(digits) >= PAN_MIN_DIGITS:
                yield groups[first][0], groups[last][1], digits, last - first + 1


def contains_pan(text):
    return any(luhn_valid(digits) for _start, _end, digits, _count in _pan_candidates(text))


def mask_pans(text):
    """تقنيع (أول 6/آخر 4) كل رقم بطاقة صالح (Luhn) بأي فواصل، وكل متتالية متصلة بطول 13–19 ولو لم تجتز Luhn."""
    candidates = sorted(
        (
            (start, end, digits)
            for start, end, digits, count in _pan_candidates(text)
            if luhn_valid(digits) or count == 1
        ),
        key=lambda candidate: (candidate[0], -(candidate[1] - candidate[0])),
    )
    spans = []
    for start, end, digits in candidates:
        if spans and start < spans[-1][1]:
            continue
        spans.append((start, end, f"{digits[:6]}******{digits[-4:]}"))
    if not spans:
        return text
    parts = []
    cursor = 0
    for start, end, replacement in spans:
        parts.append(text[cursor:start])
        parts.append(replacement)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


class PdfScanFailed(Exception):
    """تعذر استخراج نص PDF لإتمام مسح أرقام البطاقات."""


class OoxmlScanFailed(Exception):
    """تعذر فحص أجزاء أرشيف OOXML لإتمام مسح أرقام البطاقات."""


def decode_text_bytes(raw):
    if raw.startswith(UTF_16_BOMS):
        return raw.decode("utf-16").replace("\x00", "")
    for encoding in TEXT_DECODE_ENCODINGS:
        try:
            return raw.decode(encoding).replace("\x00", "")
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="ignore").replace("\x00", "")


def _utf16_bomless_variant(data):
    if data[1::2].count(0) >= data[0::2].count(0):
        return "utf-16-le"
    return "utf-16-be"


def decode_xml_part(data):
    """يفك ترميز جزء XML وفق BOM أو ترميزه المصرَّح به، مع تحييد البايتات الصفرية."""
    if data.startswith(UTF_16_BOMS):
        return data.decode("utf-16").replace("\x00", "")
    declared = XML_DECL_ENCODING_RE.search(data[:256])
    if declared:
        encoding = declared.group(1).decode("ascii")
        normalized = encoding.lower().replace("_", "-")
        if normalized == "utf-16":
            return data.decode(_utf16_bomless_variant(data)).replace("\x00", "")
        try:
            return data.decode(encoding).replace("\x00", "")
        except (UnicodeDecodeError, LookupError):
            pass
    return decode_text_bytes(data)


def _tag_with_attribute_values(match):
    values = XML_ATTR_VALUE_RE.findall(match.group())
    if not values:
        return " "
    return " " + " ".join(values) + " "


def extract_ooxml_text(uploaded_file):
    """يستخرج نص أجزاء XML من أرشيف docx/xlsx من الذاكرة بسقف حجم لمنع zip-bomb."""
    uploaded_file.seek(0)
    total = 0
    parts = []
    try:
        with zipfile.ZipFile(uploaded_file) as archive:
            for info in archive.infolist():
                if info.is_dir() or not info.filename.lower().endswith(OOXML_XML_EXTENSION):
                    continue
                with archive.open(info) as member:
                    data = member.read(OOXML_MAX_PART_BYTES + 1)
                if len(data) > OOXML_MAX_PART_BYTES or total + len(data) > OOXML_MAX_TOTAL_BYTES:
                    raise OoxmlScanFailed("OOXML part exceeds scan limit")
                total += len(data)
                part_text = XML_TAG_RE.sub(_tag_with_attribute_values, decode_xml_part(data))
                part_text = html.unescape(part_text)
                parts.append(XML_SPACE_RE.sub(" ", part_text))
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, ValueError, EOFError, zlib.error) as error:
        # ن-40: الأرشيف المشفَّر (RuntimeError) أو التالف يُرفض برسالة الفحص لا بخطأ 500.
        raise OoxmlScanFailed("invalid OOXML archive") from error
    finally:
        uploaded_file.seek(0)
    return " ".join(parts)


def extract_pdf_text(uploaded_file):
    """يستخرج نص ملف PDF لمسح أرقام البطاقات؛ يفشل إخفاقًا صريحًا عند تعذر التحليل."""
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise PdfScanFailed("pypdf is not installed") from error
    try:
        reader = PdfReader(io.BytesIO(uploaded_file.read()))
        if len(reader.pages) > PDF_MAX_PAGES:
            raise PdfScanFailed("PDF exceeds page limit")
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as error:
        raise PdfScanFailed("PDF text extraction failed") from error
    finally:
        uploaded_file.seek(0)


def content_type_for(filename):
    """نوع المحتوى الآمن لاسم ملف مسموح الامتداد (ن-40)."""
    extension = filename[filename.rfind("."):].lower() if "." in (filename or "") else ""
    return EXTENSION_CONTENT_TYPES.get(extension, "application/octet-stream")


def compute_sha256(file_object):
    digest = hashlib.sha256()
    for chunk in file_object.chunks():
        digest.update(chunk)
    file_object.seek(0)
    return digest.hexdigest()


def validate_file_common(
    uploaded_file,
    *,
    max_size_bytes,
    size_error,
    extension_error,
    magic_error,
    pan_text_error,
    pan_name_error,
    text_scan_error,
    pdf_scan_error,
    ooxml_scan_error,
):
    """خط التحقق المشترك: الحجم، الامتداد، التوقيع الرقمي، ومسح PAN في النص واسم الملف."""
    original_filename = uploaded_file.name or ""
    extension = original_filename[original_filename.rfind("."):].lower() if "." in original_filename else ""
    if uploaded_file.size > max_size_bytes:
        raise ValidationError(size_error)
    if extension not in ALLOWED_EXTENSIONS:
        raise ValidationError(extension_error)
    head = uploaded_file.read(8)
    uploaded_file.seek(0)
    signature = MAGIC_SIGNATURES.get(extension)
    if signature is not None and not head.startswith(signature):
        raise ValidationError(magic_error)
    if extension in TEXT_EXTENSIONS:
        raw = uploaded_file.read()
        uploaded_file.seek(0)
        try:
            text = decode_text_bytes(raw)
        except UnicodeDecodeError as error:  # UTF-16 مبتور
            raise ValidationError(text_scan_error) from error
        if contains_pan(text):
            raise ValidationError(pan_text_error)
    if extension in OOXML_EXTENSIONS:
        try:
            text = extract_ooxml_text(uploaded_file)
        except OoxmlScanFailed as error:
            raise ValidationError(ooxml_scan_error) from error
        if contains_pan(text):
            raise ValidationError(pan_text_error)
    if extension == PDF_EXTENSION:
        try:
            text = extract_pdf_text(uploaded_file)
        except PdfScanFailed as error:
            raise ValidationError(pdf_scan_error) from error
        if contains_pan(text):
            raise ValidationError(pan_text_error)
    if contains_pan(original_filename):
        raise ValidationError(pan_name_error)
    return {
        "original_filename": original_filename,
        "content_type": uploaded_file.content_type or "",
        "size_bytes": uploaded_file.size,
        "sha256": compute_sha256(uploaded_file),
    }


def validate_upload(workpaper, uploaded_file, pan_attestation):
    if not pan_attestation:
        raise ValidationError(_("يجب الإقرار بخلو الملف من أرقام البطاقات الكاملة قبل الرفع."))
    return validate_file_common(
        uploaded_file,
        max_size_bytes=MAX_FILE_SIZE_BYTES,
        size_error=_("حجم الملف يتجاوز الحد الأقصى المسموح."),
        extension_error=_("نوع الملف غير مسموح."),
        magic_error=_("محتوى الملف لا يطابق نوعه المعلن."),
        pan_text_error=_("لا يُرفع ملف يحتوي أرقام بطاقات كاملة؛ يُقنَّع الرقم قبل الرفع."),
        pan_name_error=_("اسم الملف يحتوي رقمًا كاملًا لبطاقة؛ يُعاد التسمية قبل الرفع."),
        text_scan_error=_("تعذر فحص محتوى الملف النصي لإثبات خلوه من أرقام البطاقات؛ يُرفض الملف."),
        pdf_scan_error=_("تعذر فحص محتوى ملف PDF لإثبات خلوه من أرقام البطاقات؛ يُرفض الملف."),
        ooxml_scan_error=_("تعذر فحص محتوى ملف المستند أو الجدول لإثبات خلوه من أرقام البطاقات؛ يُرفض الملف."),
    )
