"""وسوم الواجهة المشتركة (الهوية البصرية). ألوان الشارات من tokens.css فقط."""
import datetime
import hashlib
import os
import re

from django import template
from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.utils.formats import localize
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.timezone import template_localtime
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

from apps.core.parsing import parse_ui_date
from apps.core.preview import preview_kind as _preview_kind
from apps.core.widgets import UasDateInput

register = template.Library()

_ASSET_DIGESTS = {}  # (مسار، mtime، حجم) ← بصمة؛ لا تُعاد قراءة الملف ما دام لم يتغير


def _asset_digest(path):
    """بصمة محتوى الأصل (10 خانات)، أو None إن لم يوجد الملف المصدر."""
    found = finders.find(path)
    if not found or isinstance(found, (list, tuple)):
        return None
    stat = os.stat(found)
    key = (found, stat.st_mtime_ns, stat.st_size)
    if key not in _ASSET_DIGESTS:
        with open(found, "rb") as fh:
            _ASSET_DIGESTS[key] = hashlib.sha1(fh.read()).hexdigest()[:10]
    return _ASSET_DIGESTS[key]


@register.simple_tag
def static_v(path):
    """رابط أصل ثابت `?v=<APP_VERSION>-<بصمة المحتوى>`: رفع الإصدار يكسر الكاش (سياسة الإصدار)، والبصمة تكسره إن نُسي الرفع،
    فلا يبقى CSS/JS قديم في المتصفح مع HTML جديد (كان يُنتج صفحة دخول داخل الصدفة ومظهراً متصدّعاً)."""
    url = static(path)
    digest = _asset_digest(path)
    return f"{url}?v={settings.APP_VERSION}-{digest}" if digest else f"{url}?v={settings.APP_VERSION}"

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
    "locked": "warning",
    "inactive": "secondary",
    "active": "primary",
    "internally_approved": "outline",
    "effective": "primary",
    "archived": "secondary",
    "pending": "outline",
    "registered": "outline",
    "referred": "primary",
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
    # مهام التدقيق (EngagementStatus).
    "planned": "outline",
    "in_progress": "primary",
    "under_review": "outline",
    "reporting": "outline",
    "completed": "secondary",
    "cancelled": "secondary",
    # المهام الفرعية (tasks.Status).
    "assigned": "outline",
    "blocked": "destructive",
    "done": "secondary",
    # التقارير الدورية (ReportState) والاستيراد (ImportState).
    "issued": "primary",
    "corrected": "outline",
    "previewed": "outline",
    "committed": "primary",
    # جولات المتابعة (FollowupRoundStatus).
    "partially_done": "outline",
    "not_done": "destructive",
}


@register.simple_tag
def risk_badge(level):
    """{% risk_badge "critical" %} — critical|high|medium|low|very_low."""
    label = RISK_LABELS.get(level)
    if label is None:
        return ""
    return format_html('<span class="uas-risk uas-risk--{}">{}</span>', level.replace("_", "-"), label)


@register.simple_tag
def password_policy():
    """{% password_policy %} — يقرأ سياسة كلمات المرور (POL-IS02) من إعدادات Django هو المرجع.

    يعيد قاموساً: min_length وclasses (فئات المحارف المطلوبة) ليعرضها العداد في الواجهة إرشادياً؛
    التحقق الفعلي يبقى في مدققات الخادم دائماً.
    """
    from django.conf import settings

    validators = settings.AUTH_PASSWORD_VALIDATORS
    min_length = 12
    for validator in validators:
        if validator["NAME"].endswith("MinimumLengthValidator"):
            min_length = int(validator.get("OPTIONS", {}).get("min_length", 12))
    classes = []
    if any(v["NAME"].endswith("CharacterClassValidator") for v in validators):
        classes = ["upper", "lower", "digit", "special"]
    return {"min_length": min_length, "classes": classes}


@register.filter
def bdi(value):
    """عزل اتجاه التواريخ والأرقام (UI-006): {{ x|date:"Y/m/d"|bdi }}."""
    if isinstance(value, datetime.date):  # يشمل datetime؛ بلا هذا يُطبع التاريخ الخام بأجزاء الثانية وبتوقيت UTC
        value = localize(template_localtime(value))
    return format_html("<bdi>{}</bdi>", value)


# الذيل اللاتيني لاسم الملف: يبدأ بحرف أو رقم أو قوس، ولا يدخله قوس إلا بزوجه، فلا ينفصل قوسان بين اتجاهين
_ASCII = r"[ -'*-Z\\^-z|~]"
_PAIR = rf"\({_ASCII}*\)|\[{_ASCII}*\]|\{{{_ASCII}*\}}"
_LATIN_FILE_TAIL = re.compile(rf"(?:[0-9A-Za-z]|{_PAIR})(?:{_ASCII}|{_PAIR})*\.[0-9A-Za-z]+$")


@register.filter
def file_name(value):
    """اسم ملف معزول، ولاحقته مع ما يلاصقها من أرقام وأحرف لاتينية معزولة LTR؛ وإلا ظهر «كشف 2026.xlsx» بلاحقة قبل رقمه."""
    name = str(value)
    tail = _LATIN_FILE_TAIL.search(name)
    if tail is None:
        return bdi(name)
    return format_html('<bdi>{}<bdi dir="ltr">{}</bdi></bdi>', name[: tail.start()], tail.group())


@register.filter
def page_window(paginator, current, span=2):
    """أرقام صفحات للعرض حول الصفحة الحالية مع أول/آخر صفحة، والفجوات None."""
    current = int(current)
    total = paginator.num_pages
    numbers = {1, total}
    numbers.update(range(max(1, current - span), min(total, current + span) + 1))
    result = []
    previous = 0
    for number in sorted(numbers):
        if number - previous > 1:
            result.append(None)
        result.append(number)
        previous = number
    return result


@register.simple_tag(takes_context=True)
def page_trail(context):
    """{% page_trail as trail %} — آباء الصفحة (apps/core/trail.py): الأخير وجهة رابط الرجوع، وكلهم حلقات المسار العلوي."""
    from apps.core.trail import page_trail as build

    return build(context)


CLASSIFICATION_LABELS = {"secret": _("سري"), "limited_distribution": _("محدود التداول")}


@register.filter
def classification_label(value):
    """{{ obj.classification|classification_label }} — تسمية التصنيف أو نطاق التداول بدل رمزه المخزَّن."""
    return CLASSIFICATION_LABELS.get(value, value)


@register.filter
def display_name(obj):
    """{{ obj|display_name }} — الاسم ثنائي اللغة وفق اللغة النشطة.

    يقرأ name_en/title_en في الإنجليزية مع الرجوع إلى العربي عند غيابه،
    ويقبل أي نموذج يحمل حقول الاسم الثنائية.
    """
    if obj is None:
        return ""
    en = getattr(obj, "name_en", "") or getattr(obj, "title_en", "")
    ar = getattr(obj, "name_ar", "") or getattr(obj, "title_ar", "")
    if (get_language() or "").startswith("en") and en:
        return en
    return ar or en or ""


@register.filter
def lookup(mapping, key):
    """{{ status_labels|lookup:row.status }} — قراءة قيمة من قاموس بمفتاح متغيّر."""
    try:
        return mapping.get(key, "")
    except AttributeError:
        return ""


@register.simple_tag
def status_badge(value, label):
    """{% status_badge obj.status obj.get_status_display %}."""
    return format_html('<span class="badge" data-variant="{}">{}</span>', STATUS_VARIANTS.get(value, "secondary"), label)


@register.inclusion_tag("components/field.html")
def field(bound_field, hint=None):
    """{% field form.title_ar %} أو {% field form.name hint=... %} — بديل as_p.

    يبني aria-describedby كاملًا بمعرّفات Django الأصلية (helptext/hint/error)؛
    Django 5.2 يحفظ قيمتنا إن وُجدت ويضيف aria-invalid وrequired تلقائيًا.
    """
    described_by = []
    if bound_field.field.help_text:
        described_by.append(f"{bound_field.id_for_label}_helptext")
    if hint:
        described_by.append(f"{bound_field.id_for_label}_hint")
    if bound_field.errors:
        described_by.append(f"{bound_field.id_for_label}_error")
    if described_by:
        bound_field.field.widget.attrs["aria-describedby"] = " ".join(described_by)
    return {"field": bound_field, "hint": hint}


@register.simple_tag(takes_context=True)
def sort_header(context, field, label, cls=""):
    """{% sort_header "created_at" _("الطابع الزمني") cls="col-date" %} — رأس عمود قابل للفرز مع aria-sort (cls: صنف العمود col-*).

    يحافظ على بقية معاملات الاستعلام (فلاتر/تبويبات) ويبدّل الاتجاه عند النقر.
    """
    request = context.get("request")
    class_attr = format_html(' class="{}"', cls) if cls else ""
    if request is None:
        return format_html('<th scope="col"{}>{}</th>', class_attr, label)
    params = request.GET.copy()
    params.pop("page", None)
    active = params.get("sort") == field
    current_dir = params.get("dir")
    if active:
        new_dir = "desc" if current_dir == "asc" else "asc"
        arrow = "▼" if current_dir == "desc" else "▲"
        aria = ' aria-sort="descending"' if current_dir == "desc" else ' aria-sort="ascending"'
    else:
        new_dir = "asc"
        arrow = ""
        aria = ""
    params["sort"] = field
    params["dir"] = new_dir
    arrow_html = mark_safe(f' <span aria-hidden="true">{arrow}</span>') if arrow else ""
    link = format_html('<a href="?{}">{}{}</a>', params.urlencode(), label, arrow_html)
    return format_html('<th scope="col"{}{}>{}</th>', class_attr, mark_safe(aria), link)


class FiltersNode(template.Node):
    """نموذج GET موحّد بصنف uas-filters مع دعم اختياري لسمات HTMX."""

    DEFAULT_TRIGGER = "change delay:200ms, submit"

    def __init__(self, nodelist, **opts):
        self.nodelist = nodelist
        self.opts = opts

    def render(self, context):
        attrs = [mark_safe('method="get" class="uas-filters"')]
        action_url = self.opts.get("action_url")
        if action_url is not None:
            attrs.append(format_html('action="{}"', action_url.resolve(context)))
        hx_target = self.opts.get("hx_target")
        if hx_target is not None:
            attrs.append(format_html('hx-get="{}"', self.opts["hx_get"].resolve(context)))
            attrs.append(format_html('hx-target="{}"', hx_target.resolve(context)))
            attrs.append(format_html('hx-trigger="{}"', self.DEFAULT_TRIGGER))
            attrs.append(mark_safe('hx-swap="innerHTML" hx-select="unset" hx-push-url="true" hx-sync="this:replace"'))
            attrs.append(format_html('hx-indicator="{}"', hx_target.resolve(context)))
        inner = self.nodelist.render(context)
        return format_html("<form {}>{}</form>", mark_safe(" ".join(str(a) for a in attrs)), mark_safe(inner))


@register.tag
def filters(parser, token):
    """{% filters action_url=... hx_get=... hx_target=... %}…{% endfilters %}."""
    bits = token.split_contents()
    opts = {}
    for bit in bits[1:]:
        name, _, value = bit.partition("=")
        opts[name] = parser.compile_filter(value)
    unknown = set(opts) - {"action_url", "hx_get", "hx_target"}
    if unknown or ("hx_target" in opts and "hx_get" not in opts):
        raise template.TemplateSyntaxError("filters: الوسائط المسموحة action_url و hx_get و hx_target معًا")
    nodelist = parser.parse(("endfilters",))
    parser.delete_first_token()
    return FiltersNode(nodelist, **opts)


@register.simple_tag
def date_input(name, value="", id="", required=False, css_class=""):
    """{% date_input "from" value=request.GET.from %} — حقل التاريخ المحلي `yyyy/mm/dd` للقوالب اليدوية (المرشحات).

    السمات من UasDateInput وحدها (مصدر واحد مع النماذج)؛ القيمة الصالحة تُعرض بصيغة العرض، وغير الصالحة تُعرض مهرَّبة كما هي
    ليراها المستخدم (الخادم هو من يرفضها).
    """
    parsed = parse_ui_date(value) if value else None
    shown = parsed.strftime("%Y/%m/%d") if parsed else (value or "")
    attrs = {}
    if id:
        attrs["id"] = id
    if required:
        attrs["required"] = True
    if css_class:
        attrs["class"] = css_class
    return UasDateInput().render(name, shown or None, attrs=attrs)  # ناتج أداة Django (SafeString مهرَّب)


@register.filter(name="preview_kind")
def preview_kind_filter(filename, size=None):
    """{{ f.original_filename|preview_kind:f.size_bytes }} ← "pdf" | "image" | "text" | "" (لا معاينة)."""
    return _preview_kind(filename, size)
