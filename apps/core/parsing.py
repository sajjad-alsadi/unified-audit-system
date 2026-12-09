from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _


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
    if not value:
        return None
    try:
        return parse_date(value)
    except (TypeError, ValueError):
        return None
