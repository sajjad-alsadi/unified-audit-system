from datetime import datetime

from django.utils.translation import gettext as _

# الأرقام الهندية (٠-٩) والفارسية (۰-۹) تُحوَّل إلى لاتينية قبل التحليل (PRD F5: أرقام لاتينية دائماً)
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
UI_DATE_FORMATS = ("%Y/%m/%d", "%Y-%m-%d")  # قائمة مغلقة: صيغة العرض وISO فقط (انظر config/formats)


def normalize_digits(value):
    return value.translate(_DIGITS)


def parse_ui_date(value):
    """يحلّل تاريخاً بصيغة `yyyy/mm/dd` أو ISO (أرقام لاتينية أو هندية/فارسية) ويعيد date أو None؛ ما سواه يُرفض (فشل مغلق)."""
    if not isinstance(value, str):
        return None
    raw = normalize_digits(value).strip()
    if not raw or not raw.isascii():
        return None
    for fmt in UI_DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def clean_date_range(request):
    """يقرأ فلتري from/to من سلسلة الاستعلام ويتحقق من بنية التاريخ.

    يعيد (date_from, date_to, error)؛ القيم غير الصحيحة تُتجاهل
    مع إعادة رسالة خطأ تُعرض للمستخدم بدل إسقاط الطلب بخطأ 500.
    """
    raw_from = request.GET.get("from", "")
    raw_to = request.GET.get("to", "")
    date_from = _parse_date(raw_from)
    date_to = _parse_date(raw_to)
    error = None
    if (raw_from and date_from is None) or (raw_to and date_to is None):
        error = str(_("قيمة التاريخ في المرشِّح غير صحيحة؛ تم تجاهل القيمة غير الصالحة."))
    return date_from, date_to, error


def _parse_date(value):
    return parse_ui_date(value) if value else None
