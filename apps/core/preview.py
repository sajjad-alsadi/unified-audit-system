"""معاينة المستندات المرفوعة داخل النظام (tasks/plan-document-preview.md).

الأمان قبل الراحة: نوع المحتوى يُشتق **من امتداد اسم الملف عبر خريطة ثابتة** لا من الحقل المحفوظ ولا ما أرسله المرفوع؛ ولا HTML ولا SVG ولا XML
في القائمة؛ والاستجابة تحمل ترويسات تمنع التخمين (nosniff) والتخزين المؤقت وتسمح بالتضمين في إطار **من الأصل نفسه** وحده (SAMEORIGIN +
frame-ancestors 'self') بينما تبقى صفحات النظام كلها `X-Frame-Options: DENY`. ملفات DOCX/XLSX بلا معاينة (لا عارض آمن بلا خدمة تحويل خارجية).
"""
import codecs
import os

from django.conf import settings
from django.http import FileResponse, HttpResponse
from django.utils.translation import gettext as _

from apps.workpapers.evidence import TEXT_DECODE_ENCODINGS, UTF_16_BOMS

# الامتداد ← (نوع العرض في النافذة، نوع المحتوى الثابت)
PREVIEW_TYPES = {
    ".pdf": ("pdf", "application/pdf"),
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".txt": ("text", "text/plain; charset=utf-8"),
    ".csv": ("text", "text/plain; charset=utf-8"),
}
DEFAULT_PREVIEW_MAX_BYTES = 25 * 1024 * 1024
PREVIEW_TEXT_LIMIT = 256 * 1024

# PDF: لا `sandbox` ولا `default-src 'none'` لأن عارض PDF المدمج في Chromium يُحجب في سياق معزول؛ يكفي منع التضمين الخارجي (قيد موثَّق في الخطة §4).
CSP_PDF = "frame-ancestors 'self'"
CSP_STATIC = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'; sandbox"


def preview_max_bytes():
    return getattr(settings, "PREVIEW_MAX_BYTES", DEFAULT_PREVIEW_MAX_BYTES)


def preview_kind(filename, size=None):
    """نوع العرض ("pdf" | "image" | "text") أو "" إن لم تكن المعاينة متاحة (نوع غير مدعوم أو حجم فوق السقف)."""
    entry = PREVIEW_TYPES.get(os.path.splitext(filename or "")[1].lower())
    if entry is None:
        return ""
    if size is not None and size > preview_max_bytes():
        return ""
    return entry[0]


def _decode(raw, truncated=False):
    """فك ترميز النص بمنطق مسار الرفع نفسه (UTF-16 بـBOM ثم utf-8-sig/cp1256/latin-1).

    عند الاقتطاع (`truncated`) يُستعمل فكّ تزايدي غير نهائي فيُهمَل ما بقي من حرف متعدد البايتات مقطوع في آخر المقطع بدل أن يفشل
    الفك فيُعاد تفسير المقطع كله بترميز بديل ويفسد النص (ملاحظة Codex على PR #145). وبلا اقتطاع يبقى الفك صارماً."""
    encodings = ("utf-16",) if raw.startswith(UTF_16_BOMS) else TEXT_DECODE_ENCODINGS
    for encoding in encodings:
        try:
            if truncated:
                text = codecs.getincrementaldecoder(encoding)(errors="strict").decode(raw, final=False)
            else:
                text = raw.decode(encoding)
            return text.replace("\x00", "")
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="ignore").replace("\x00", "")


def _harden(response, kind):
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store, private"
    response["Pragma"] = "no-cache"
    response["X-Frame-Options"] = "SAMEORIGIN"
    response["Content-Security-Policy"] = CSP_PDF if kind == "pdf" else CSP_STATIC
    return response


def preview_response(fieldfile, filename, size):
    """استجابة معاينة آمنة؛ 415 لما لا يُعاين (يُستدعى بعد فحص الرؤية والتسجيل في العرض)."""
    kind = preview_kind(filename, size)
    if not kind:
        return HttpResponse(status=415)
    content_type = PREVIEW_TYPES[os.path.splitext(filename)[1].lower()][1]
    if kind == "text":
        with fieldfile.open("rb") as handle:
            raw = handle.read(PREVIEW_TEXT_LIMIT + 1)
        truncated = len(raw) > PREVIEW_TEXT_LIMIT
        text = _decode(raw[:PREVIEW_TEXT_LIMIT], truncated)
        if truncated:
            text += "\n\n… " + _("اقتُطع العرض؛ نزِّل الملف كاملاً.")
        response = HttpResponse(text.encode("utf-8"), content_type=content_type)
        response["Content-Disposition"] = "inline"
    else:
        response = FileResponse(fieldfile.open("rb"), as_attachment=False, filename=filename, content_type=content_type)
    return _harden(response, kind)
