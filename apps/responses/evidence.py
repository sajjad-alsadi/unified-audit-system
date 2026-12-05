from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from apps.responses.models import MAX_ATTACHMENT_BYTES
from apps.workpapers.evidence import ALLOWED_EXTENSIONS
from apps.workpapers.evidence import MAGIC_SIGNATURES
from apps.workpapers.evidence import TEXT_EXTENSIONS
from apps.workpapers.evidence import compute_sha256
from apps.workpapers.evidence import contains_pan


def validate_response_attachment(uploaded_file):
    original_filename = uploaded_file.name or ""
    extension = (
        original_filename[original_filename.rfind("."):].lower()
        if "." in original_filename
        else ""
    )
    if uploaded_file.size > MAX_ATTACHMENT_BYTES:
        raise ValidationError(
            _("حجم مرفق الرد يتجاوز الحد الأقصى 10MB (§11.1).")
        )
    if extension not in ALLOWED_EXTENSIONS:
        raise ValidationError(_("نوع مرفق الرد غير مسموح (§11.1)."))
    head = uploaded_file.read(8)
    uploaded_file.seek(0)
    signature = MAGIC_SIGNATURES.get(extension)
    if signature is not None and not head.startswith(signature):
        raise ValidationError(_("محتوى مرفق الرد لا يطابق نوعه المعلن (B5)."))
    if extension in TEXT_EXTENSIONS:
        try:
            text = uploaded_file.read().decode("utf-8", errors="ignore")
        except Exception:
            text = ""
        uploaded_file.seek(0)
        if contains_pan(text):
            raise ValidationError(
                _("لا يُرفع مرفق يحتوي أرقام بطاقات كاملة؛ يُقنَّع الرقم قبل الرفع (B11 و§12.4).")
            )
    if contains_pan(original_filename):
        raise ValidationError(
            _("اسم الملف يحتوي رقماً كاملاً لبطاقة؛ يُعاد التسمية قبل الرفع (§12.4).")
        )
    return {
        "original_name": original_filename,
        "content_type": uploaded_file.content_type or "",
        "size_bytes": uploaded_file.size,
        "sha256": compute_sha256(uploaded_file),
    }
