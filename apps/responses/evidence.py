from django.utils.translation import gettext_lazy as _

from apps.responses.models import MAX_ATTACHMENT_BYTES
from apps.workpapers.evidence import validate_file_common


def validate_response_attachment(uploaded_file):
    metadata = validate_file_common(
        uploaded_file,
        max_size_bytes=MAX_ATTACHMENT_BYTES,
        size_error=_("حجم مرفق الرد يتجاوز الحد الأقصى 10MB."),
        extension_error=_("نوع مرفق الرد غير مسموح."),
        magic_error=_("محتوى مرفق الرد لا يطابق نوعه المعلن."),
        pan_text_error=_("لا يُرفع مرفق يحتوي أرقام بطاقات كاملة؛ يُقنَّع الرقم قبل الرفع."),
        pan_name_error=_("اسم الملف يحتوي رقمًا كاملًا لبطاقة؛ يُعاد التسمية قبل الرفع."),
        text_scan_error=_("تعذر فحص محتوى الملف النصي لإثبات خلوه من أرقام البطاقات؛ يُرفض الملف."),
        pdf_scan_error=_("تعذر فحص محتوى ملف PDF لإثبات خلوه من أرقام البطاقات؛ يُرفض الملف."),
        ooxml_scan_error=_("تعذر فحص محتوى ملف المستند أو الجدول لإثبات خلوه من أرقام البطاقات؛ يُرفض الملف."),
    )
    return {
        "original_name": metadata["original_filename"],
        "content_type": metadata["content_type"],
        "size_bytes": metadata["size_bytes"],
        "sha256": metadata["sha256"],
    }
