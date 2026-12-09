import hashlib
import io
import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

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

PAN_CANDIDATE_RE = re.compile(r"\d(?:[ -]?\d){12,18}")
SEPARATORS_RE = re.compile(r"[ -]")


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


def contains_pan(text):
    for match in PAN_CANDIDATE_RE.finditer(text):
        digits = SEPARATORS_RE.sub("", match.group())
        if 13 <= len(digits) <= 19 and luhn_valid(digits):
            return True
    return False


class PdfScanFailed(Exception):
    """تعذر استخراج نص PDF لإتمام مسح أرقام البطاقات."""


def extract_pdf_text(uploaded_file):
    """يستخرج نص ملف PDF لمسح أرقام البطاقات؛ يفشل إخفاقًا صريحًا عند تعذر التحليل."""
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise PdfScanFailed("pypdf is not installed") from error
    try:
        reader = PdfReader(io.BytesIO(uploaded_file.read()))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as error:
        raise PdfScanFailed("PDF text extraction failed") from error
    finally:
        uploaded_file.seek(0)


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
    pdf_scan_error,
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
        try:
            text = uploaded_file.read().decode("utf-8", errors="ignore")
        except (OSError, ValueError):
            text = ""
        uploaded_file.seek(0)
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
        pdf_scan_error=_("تعذر فحص محتوى ملف PDF لإثبات خلوه من أرقام البطاقات؛ يُرفض الملف."),
    )
