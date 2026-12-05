"""وسوم الواجهة المشتركة (الهوية البصرية). ألوان الشارات من tokens.css فقط."""
from django import template
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

register = template.Library()

# درجات الخطر الخمس وفق نموذج التقرير المعتمد (PRD 4.2.2).
RISK_LABELS = {
    "critical": _("حرج"),
    "high": _("عالي"),
    "medium": _("متوسط"),
    "low": _("منخفض"),
    "very_low": _("منخفض جداً"),
}

# شكل شارة الحالة (variant في Basecoat). القيم غير المعرّفة تظهر بالشكل الثانوي.
STATUS_VARIANTS = {
    "draft": "secondary",
    "internally_approved": "outline",
    "effective": "primary",
    "archived": "secondary",
    "pending": "outline",
    "approved": "primary",
    "rejected": "destructive",
    "executed": "secondary",
    "submitted_for_review": "outline",
    "reviewed": "primary",
    "returned_for_revision": "destructive",
    "sent_to_auditee": "outline",
    "awaiting_response": "outline",
    "responded": "outline",
    "in_treatment": "primary",
    "closed": "secondary",
}


@register.simple_tag
def risk_badge(level):
    """{% risk_badge "critical" %} — critical|high|medium|low|very_low."""
    label = RISK_LABELS.get(level)
    if label is None:
        return ""
    return format_html('<span class="uas-risk uas-risk--{}">{}</span>', level.replace("_", "-"), label)


@register.simple_tag
def status_badge(value, label):
    """{% status_badge obj.status obj.get_status_display %}."""
    return format_html('<span class="badge" data-variant="{}">{}</span>', STATUS_VARIANTS.get(value, "secondary"), label)
