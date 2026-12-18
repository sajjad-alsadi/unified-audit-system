"""قواعد مدقق قوالب الواجهة (حاجزا G1/G2). كل دالة تعيد أرقام الأسطر (من 1) للمخالفات."""
import re
from html.parser import HTMLParser

RULES = (
    "translate_as_outside_block",  # متغير ترجمة خارج block في قالب وارث ← يصير فارغاً (خلل شارة حالة المستخدم)
    "raw_choice_output",          # قيمة تعداد خام بدل get_<field>_display (q2 / secret)
    "empty_th",                   # رأس عمود فارغ بلا نص sr-only (axe: empty-table-header)
    "native_date_input",          # type=date الأصلي يعرض mm/dd/yyyy ويخالف PRD F5
    "native_date_widget",         # ما يماثله في نماذج Django (DateInput type=date)
    "form_in_cell",               # <form> كاملة داخل <td> (فيض وتداخل في الخلايا)
    "raw_h1",                     # <h1> خام بدل components/page_header.html
    "table_without_class",        # جدول بلا صنف (يخرج عن نظام الجداول)
    "button_without_variant",     # زر بلا data-variant ← مظهره يحدده سياق الحاوية لا الزر
    "button_invalid_variant",     # درجة زر خارج الدرجات الأربع (primary/outline/ghost/destructive)
    "table_button_not_compact",   # زر داخل خلية جدول بحجم غير مدمج (يضخّم الصف: 40px بدل 32px)
    "auth_page_off_auth_layout",  # صفحة مصادقة لا ترث layouts/auth.html (تشريح واحد: بطاقة header + section)
    "page_without_archetype",     # صفحة ترث base.html مباشرة بدل هيكل layouts/ (الرأس والإيقاع بيد الصفحة)
    "download_link_boosted",      # رابط تنزيل (مسار من نوع download) بلا hx-boost="false": التعزيز يجلب الملف بـXHR بدل تنزيله
    "nav_hardcoded_link",         # رابط قائمة جانبية مكتوب يدوياً بدل سجل apps/core/navigation.py (صلاحياته وأيقونته ونشاطه من مصدر واحد)
)

_TEMPLATE_VAR = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.S)


def _line(text, index):
    return text.count("\n", 0, index) + 1


def translate_as_outside_block(text):
    if not re.search(r"\{%\s*extends\b", text):
        return []
    first_block = re.search(r"\{%\s*block\b", text)
    if not first_block:
        return []
    head, body = text[: first_block.start()], text[first_block.start():]
    hits = []
    for m in re.finditer(r"\{%\s*(?:translate|trans|blocktranslate|blocktrans)\b[^%]*?\bas\s+(\w+)", head):
        if re.search(r"\b" + re.escape(m.group(1)) + r"\b", body):
            hits.append(_line(text, m.start()))
    return hits


def raw_choice_outputs(text, fields):
    if not fields:
        return []
    alternatives = "|".join(re.escape(f) for f in sorted(fields))
    rx = re.compile(r"\{\{\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\.(?:%s)\s*(?:\|[^}]*)?\}\}" % alternatives)
    hits = []
    for m in rx.finditer(text):
        if m.group(1).split(".")[0] in ("form", "errors"):
            continue
        line_start = text.rfind("\n", 0, m.start()) + 1
        prefix = text[line_start:m.start()]
        if re.search(r"=\s*[\"'][^\"'<>]*$", prefix):
            continue  # داخل قيمة سمة HTML (data-*, value=...) لا عرض للمستخدم
        if prefix.rfind("<code") > prefix.rfind("</code>"):
            continue  # عرض الرمز التقني عمداً (event_code وأمثاله)
        hits.append(_line(text, m.start()))
    return hits


def empty_th(text):
    return [_line(text, m.start()) for m in re.finditer(r"<th\b[^>]*>\s*</th>", text)]


def native_date_inputs(text):
    return [_line(text, m.start()) for m in re.finditer(r"type\s*=\s*[\"'](?:date|datetime-local)[\"']", text)]


def native_date_widgets(py_text):
    return [_line(py_text, m.start()) for m in re.finditer(r"[\"']type[\"']\s*:\s*[\"'](?:date|datetime-local)[\"']", py_text)]


def form_in_cell(text):
    return [_line(text, m.start()) for m in re.finditer(r"<td\b[^>]*>(.*?)</td>", text, re.S) if "<form" in m.group(1)]


def raw_h1(text):
    if re.search(r"\{%\s*extends\s+[\"']base_auth\.html[\"']", text) or not re.search(r"\{%\s*extends\b", text):
        return []
    if "page_header" in text:
        return []
    return [_line(text, m.start()) for m in re.finditer(r"<h1\b", text)]


def table_without_class(text):
    return [_line(text, m.start()) for m in re.finditer(r"<table\b(?![^>]*\bclass\s*=)[^>]*>", text)]


_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
COMPACT_SIZES = {"sm", "xs", "icon-xs", "icon-sm"}


class _CellButtons(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.stack, self.hits = [], []

    def handle_starttag(self, tag, attrs):
        raw = self.get_starttag_text() or ""
        d = dict(attrs)
        if "btn" in (d.get("class") or "").split() and "td" in self.stack:
            size = re.search(r"data-size\s*=\s*\"([^\"]*)\"", raw)
            if not size or size.group(1) not in COMPACT_SIZES:
                self.hits.append(self.getpos()[0])
        if tag not in _VOID and not raw.rstrip().endswith("/>"):
            self.stack.append(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i] == tag:
                del self.stack[i:]
                break


def table_button_not_compact(text):
    """زر داخل خلية جدول بحجم غير مدمج: صفوف الجدول تحتفظ بكثافتها (--control-h-sm 32px)."""
    parser = _CellButtons()
    parser.feed(text)
    return parser.hits


BUTTON_VARIANTS = {"primary", "outline", "ghost", "destructive"}


def button_invalid_variant(text):
    """زر بدرجة خارج الدرجات الأربع (قيم ثابتة فقط؛ القيم الديناميكية خارج النطاق)."""
    hits = []
    for m in re.finditer(r"<(?:a|button)\b[^>]*>", text):
        tag = m.group(0)
        cls = re.search(r"class\s*=\s*\"([^\"]*)\"", tag)
        var = re.search(r"data-variant\s*=\s*\"([^\"]*)\"", tag)
        if not cls or not var or "btn" not in _TEMPLATE_VAR.sub(" ", cls.group(1)).split():
            continue
        value = var.group(1)
        if "{" not in value and value not in BUTTON_VARIANTS:
            hits.append(_line(text, m.start()))
    return hits


def button_without_variant(text):
    hits = []
    for m in re.finditer(r"<(?:a|button)\b[^>]*>", text):
        tag = m.group(0)
        cls = re.search(r"class\s*=\s*\"([^\"]*)\"", tag)
        if not cls or "data-variant" in tag:
            continue
        if "btn" in _TEMPLATE_VAR.sub(" ", cls.group(1)).split():
            hits.append(_line(text, m.start()))
    return hits


def page_without_archetype(text):
    """قالب صفحة يرث base.html مباشرة (لا هيكلاً من layouts/ ولا base_auth)؛ المرجع: tasks/plan-ui-archetypes.md."""
    m = re.search(r"\{%\s*extends\s+[\"']base\.html[\"']\s*%\}", text)
    return [_line(text, m.start())] if m else []


def download_link_boosted(text, download_names):
    """رابط مسار `download` بلا `hx-boost="false"`؛ المرجع: tasks/plan-ui-shell-interaction.md §3.2-5."""
    hits = []
    for m in re.finditer(r"<a\b[^>]*>", text):
        tag = m.group(0)
        if re.search(r"hx-boost=[\"']false[\"']", tag):
            continue
        for name in download_names:
            if re.search(r"\{%\s*url\s+[\"']" + re.escape(name) + r"[\"']", tag):
                hits.append(_line(text, m.start()))
                break
    return hits


def nav_hardcoded_link(text):
    """رابط `uas-nav__link` بـ`{% url %}` مكتوب في قالب؛ روابط التذييل (الملف الشخصي) معلَّمة `uas-nav__foot` ومستثناة."""
    hits = []
    for m in re.finditer(r"<a\b[^>]*>", text):
        tag = m.group(0)
        classes = re.search(r"class=[\"']([^\"']*)[\"']", tag)
        if not classes or "uas-nav__link" not in classes.group(1).split() or "uas-nav__foot" in classes.group(1).split():
            continue
        if re.search(r"href=[\"']\{%\s*url\b", tag):
            hits.append(_line(text, m.start()))
    return hits


AUTH_PAGES = ("login", "login_totp", "login_recovery", "forgot", "reset", "reset_invalid", "mfa_setup", "recovery_codes", "force_change")


def auth_page_off_auth_layout(text):
    """قالب صفحة مصادقة لا يرث layouts/auth.html؛ المرجع: tasks/plan-ui-auth-forms.md §2.1."""
    if re.search(r"\{%\s*extends\s+[\"']layouts/auth\.html[\"']\s*%\}", text):
        return []
    return [1]
