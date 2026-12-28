"""حقول قوالب الكتب وفحصها وتعبئتها (docs/specs/correspondence.md §7.3).

الاستبدال نصي ومن قائمة مغلقة، لا بمحرك قوالب Django، فلا ينفَّذ نص المستخدم. وهو مرور واحد:
قيمة فيها `{` تُطبع كما هي ولا تُستبدل ثانية. والتهريب عند العرض وعند توليد PDF.

ومسودة الكتاب تحفظ حقولها البنيوية `DEFERRED` رموزاً لا قيماً (`fill_deferring`)، فتتبع مصدرها متى تغيّر: مرجع التكليف من
المهمة، وأعداد كتاب البدء والتقرير وتواريخهما من سجل البريد (`deferred_values`). وأقواس بقية القيم تُضعَّف في المحفوظ،
ويعيدها `render` بمرور واحد من اليسار، فلا تلتبس قيمة بالحقل.
"""
import re
from collections.abc import Mapping

from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.correspondence.models import Kind, TemplateKey
from apps.universe.models import EntityType

FIELDS = {
    "رقم_المهمة": gettext_lazy("التسلسل والفصل والسنة، مثل 2/4/26."),
    "المخاطَب": gettext_lazy("الجهة بصيغة المخاطبة، مثل «السيد مدير قسم الأمثلة المحترم»."),
    "صفة_الجهة": gettext_lazy("«قسمكم» أو «فرعكم» أو «مكتبكم» أو «مركزكم» أو «جهتكم»، بحسب نوع الجهة."),
    "صفة_الجهة_الموقرة": gettext_lazy("صفة الجهة مع التوقير، مثل «قسمكم الموقر»."),
    "اسم_الجهة": gettext_lazy("اسم الجهة كما في عالم التدقيق."),
    "عنوان_المهمة": gettext_lazy("عنوان مهمة التدقيق."),
    "سنة_الخطة": gettext_lazy("سنة خطة التدقيق التي فيها المهمة."),
    "مرجع_التكليف": gettext_lazy("مرجع التكليف بالمهمة غير المجدولة."),
    "عدد_كتاب_البدء": gettext_lazy("عدد كتاب البدء في سجل البريد."),
    "تاريخ_كتاب_البدء": gettext_lazy("تاريخ كتاب البدء في سجل البريد."),
    "عدد_التقرير": gettext_lazy("عدد التقرير النهائي في سجل البريد."),
    "تاريخ_التقرير": gettext_lazy("تاريخ التقرير النهائي في سجل البريد."),
}
REGISTER_FIELDS = ("عدد_كتاب_البدء", "تاريخ_كتاب_البدء", "عدد_التقرير", "تاريخ_التقرير")
_REGISTER = frozenset(REGISTER_FIELDS)
_START = frozenset({"رقم_المهمة"})
_END = _REGISTER | {"اسم_الجهة"}
REQUIRED = {
    TemplateKey.START_SCHEDULED: _START,
    TemplateKey.START_UNSCHEDULED: _START | {"مرجع_التكليف"},
    TemplateKey.END_SCHEDULED: _END,
    TemplateKey.END_UNSCHEDULED: _END,
}
# حقول لا قيمة لها في القالب: المجدولة بلا تكليف، وغيرها خارج الخطة، وكتاب البدء يسبق ما يذكره كتاب الانتهاء
_WITHOUT_SOURCE = {
    TemplateKey.START_SCHEDULED: _REGISTER | {"مرجع_التكليف"},
    TemplateKey.START_UNSCHEDULED: _REGISTER | {"سنة_الخطة"},
    TemplateKey.END_SCHEDULED: frozenset({"مرجع_التكليف"}),
    TemplateKey.END_UNSCHEDULED: frozenset({"سنة_الخطة"}),
}
_ENTITY_WORDS = {
    EntityType.DEPARTMENT: ("قسمكم", "قسمكم الموقر"),
    EntityType.BRANCH: ("فرعكم", "فرعكم الموقر"),
    EntityType.OFFICE: ("مكتبكم", "مكتبكم الموقر"),
    EntityType.ISSUANCE_CENTER: ("مركزكم", "مركزكم الموقر"),
}
_OTHER_ENTITY_WORDS = ("جهتكم", "جهتكم الموقرة")
SAMPLE_VALUES = {
    "رقم_المهمة": "2/4/26",
    "المخاطَب": "السيد مدير قسم الأمثلة المحترم",
    "صفة_الجهة": "قسمكم",
    "صفة_الجهة_الموقرة": "قسمكم الموقر",
    "اسم_الجهة": "قسم الأمثلة",
    "عنوان_المهمة": "تدقيق أعمال قسم الأمثلة",
    "سنة_الخطة": "2026",
    "مرجع_التكليف": "تكليف تجريبي 15",
    "عدد_كتاب_البدء": "4/1/40",
    "تاريخ_كتاب_البدء": "2026/10/05",
    "عدد_التقرير": "4/1/52",
    "تاريخ_التقرير": "2026/12/15",
}
COMMISSION_REF = "مرجع_التكليف"
DEFERRED = (COMMISSION_REF, *REGISTER_FIELDS)
_DEFERRED = re.compile(r"\{\{|\}\}|\{(" + "|".join(DEFERRED) + r")\}")
_TOKEN = re.compile(r"\{([^{}\r\n]*)\}")
# الاسم الملاصق للقوس المنفرد؛ والحركات ليست من \w
_STRAY_BRACE = re.compile(r"\{([\w\u064b-\u0652]*)|([\w\u064b-\u0652]*)\}")


def available_fields(key: str) -> list[str]:
    """حقول هذا القالب، بترتيب `FIELDS`."""
    return [name for name in FIELDS if name not in _WITHOUT_SOURCE[key]]


def problems(key: str, texts: Mapping[str, str]) -> list[str]:
    """أسباب رفض النصوص، كل سبب باسم حقله؛ فارغة إن صلحت."""
    used, stray = {}, {}  # بترتيب الظهور وبلا تكرار
    for text in texts.values():
        used |= dict.fromkeys(_TOKEN.findall(text))
        stray |= dict.fromkeys(before or after for before, after in _STRAY_BRACE.findall(_TOKEN.sub(" ", text)))
    found = [
        _("قوس الحقل «%(name)s» ناقص. اكتب الحقل بين قوسين على سطر واحد: {اسم_الحقل}.") % {"name": name}
        if name
        else _("في النص قوس بلا اسم حقل. اكتب الحقل بين قوسين على سطر واحد: {اسم_الحقل}، أو احذف القوس.")
        for name in stray
    ]
    for name in used:
        if not name.strip():
            found.append(_("في النص قوسان {} بلا اسم حقل. اكتب بينهما اسم حقل من القائمة أو احذفهما."))
        elif name not in FIELDS:
            found.append(_("الحقل {%(name)s} غير معروف. استعمل حقلاً من القائمة.") % {"name": name})
        elif name in _WITHOUT_SOURCE[key]:
            found.append(_("الحقل {%(name)s} لا قيمة له في هذا القالب.") % {"name": name})
    if not stray:  # القوس الناقص قد يكون قوس الحقل الإلزامي نفسه
        missing = (name for name in FIELDS if name in REQUIRED[key] and name not in used)
        found += [_("الحقل {%(name)s} إلزامي في هذا القالب.") % {"name": name} for name in missing]
    return found


def unfilled_field(texts) -> str | None:
    """اسم أول حقل معروف بقي رمزه في هذه النصوص. وما سواه من الأقواس نص عادي."""
    return next((name for text in texts for name in _TOKEN.findall(text) if name in FIELDS), None)


def fill(text: str, values: Mapping[str, str]) -> str:
    """النص بقيم حقوله. حقل بلا قيمة خطأ (`KeyError`) لا نص يُطبع."""
    return _TOKEN.sub(lambda match: values[match[1]], text)


def fill_deferring(text: str, values: Mapping[str, str | None]) -> str:
    """كـ`fill`، وتبقى الحقول البنيوية في مواضعها وتُضعَّف الأقواس كلها عداها. يُقرأ بـ`render` وحدها."""
    parts = _TOKEN.split(text)  # نص، اسم حقل، نص، ...
    parts[::2] = map(escape, parts[::2])
    parts[1::2] = [_stored(name, values[name]) for name in parts[1::2]]
    return "".join(parts)


def _stored(name, value):
    return f"{{{name}}}" if name in DEFERRED else escape(value)


def escape(text: str) -> str:
    return text.replace("{", "{{").replace("}", "}}")


def deferred_values(letter) -> dict[str, str | None]:
    """قيم الحقول البنيوية للكتاب الآن، وNone لما لا قيمة له: المجدولة بلا مرجع، وعدد كتاب البدء حتى يُعرف."""
    values = {COMMISSION_REF: letter.deferred_reference}
    if letter.kind == Kind.END:
        report = letter.about_report
        # ما صدر قبل السجل برقمه القديم وتاريخ إصداره
        issued_on = report.official_dated_on or report.issued_at and timezone.localdate(report.issued_at)
        report_reference = report.display_number, issued_on
        numbers = [part for number, on in (letter.start_reference, report_reference) for part in (number, on and f"{on:%Y/%m/%d}")]
        values |= zip(REGISTER_FIELDS, numbers, strict=True)
    return values


def render(text: str, values: Mapping[str, str | None]) -> str:
    """نص المسودة المحفوظ كما يُطبع. وما لا قيمة له يبقى رمزه ظاهراً."""
    return _DEFERRED.sub(lambda match: _resolved(match, values), text)


def _resolved(match, values):
    if match[1] is None:
        return match[0][0]
    value = values.get(match[1])
    return match[0] if value is None else value


def deferred_names(text: str) -> set[str]:
    """الحقول البنيوية التي في المحفوظ نفسه، لا قيم تشبهها."""
    return {match[1] for match in _DEFERRED.finditer(text)} - {None}


def carries_reference(text: str) -> bool:
    """هل في المحفوظ حقل مرجع التكليف نفسه، لا قيمة تشبهه؟"""
    return COMMISSION_REF in deferred_names(text)


def unfilled_deferring(texts, values: Mapping[str, str | None]) -> str | None:
    """كـ`unfilled_field` لنص محفوظ بالتأجيل: القوس المضعّف نص عادي، والحقل البنيوي مملوء ما دامت له قيمة."""

    def left(match):
        if match[1] is None:
            return ""
        return match[0] if values.get(match[1]) is None else " "

    return unfilled_field(_DEFERRED.sub(left, text) for text in texts)


def printed_engagement_number(engagement) -> str:
    """التسلسل/الفصل/آخر رقمين من السنة."""
    return f"{engagement.sequence}/{engagement.quarter_number}/{engagement.engagement_year % 100:02d}"


def engagement_values(engagement) -> dict[str, str]:
    """ما تعطيه المهمة وخطتها. وأعداد الكتب والتقارير من السجل (`deferred_values`)، فليست هنا."""
    entity = engagement.linked_entity
    words, honoured = _ENTITY_WORDS.get(entity.entity_type, _OTHER_ENTITY_WORDS)
    is_department = entity.entity_type == EntityType.DEPARTMENT
    values = {
        "رقم_المهمة": printed_engagement_number(engagement),
        "المخاطَب": f"السيد مدير {entity.name_ar} المحترم" if is_department else f"{entity.name_ar} المحترمون",
        "صفة_الجهة": words,
        "صفة_الجهة_الموقرة": honoured,
        "اسم_الجهة": entity.name_ar,
        "عنوان_المهمة": engagement.title_ar,
    }
    if engagement.is_unscheduled:
        values[COMMISSION_REF] = engagement.commission_ref
    else:
        values["سنة_الخطة"] = str(engagement.plan_item.annual_plan.year)
    return values
