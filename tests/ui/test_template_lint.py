"""حاجزا G1/G2: مدقق القوالب وعدّادات الاتساق (tasks/plan-ui-reimagine.md §1.3).

كل قاعدة تُثبَت أولاً بقصاصات اصطناعية سيئة وجيدة (يجب أن تكشف الأولى ولا تُزعج الثانية)،
ثم تُطبَّق على قوالب المشروع بنمط الـratchet نفسه المستعمل في tests/test_design_system.py:
لا زيادة في المخالفات، وعند الانخفاض يُحدَّث الحد:  UPDATE_UI_BASELINE=1 python manage.py test tests.ui.test_template_lint
"""
import json
import os
from pathlib import Path

from django.apps import apps
from django.test import SimpleTestCase

from tests.test_design_system import GALLERY, ROOT, rel, template_files
from tests.ui import lint
from tests.ui.route_kinds import ROUTE_KINDS

DOWNLOAD_ROUTES = sorted(name for name, kind in ROUTE_KINDS.items() if kind == "download")
BASELINE = Path(__file__).resolve().parent.parent / "ui_baseline.json"


class TranslateAsOutsideBlockTests(SimpleTestCase):
    def test_flags_variable_defined_outside_block_and_used_inside(self):
        t = '{% extends "base.html" %}\n{% translate "نشط" as t_active %}\n{% block content %}{{ t_active }}{% endblock %}'
        self.assertEqual(lint.translate_as_outside_block(t), [2])

    def test_allows_definition_inside_block(self):
        t = '{% extends "base.html" %}\n{% block content %}{% translate "نشط" as t_active %}{{ t_active }}{% endblock %}'
        self.assertEqual(lint.translate_as_outside_block(t), [])

    def test_ignores_non_extending_templates(self):
        t = '{% translate "نشط" as t_active %}{{ t_active }}'
        self.assertEqual(lint.translate_as_outside_block(t), [])

    def test_unused_variable_is_not_flagged(self):
        t = '{% extends "base.html" %}{% translate "x" as unused %}{% block content %}hi{% endblock %}'
        self.assertEqual(lint.translate_as_outside_block(t), [])


class RawChoiceOutputTests(SimpleTestCase):
    FIELDS = {"quarter", "classification"}

    def test_flags_raw_choice_output(self):
        self.assertEqual(lint.raw_choice_outputs("<dd>{{ engagement.quarter }}</dd>", self.FIELDS), [1])

    def test_allows_get_display(self):
        self.assertEqual(lint.raw_choice_outputs("<dd>{{ engagement.get_quarter_display }}</dd>", self.FIELDS), [])

    def test_ignores_form_widgets(self):
        self.assertEqual(lint.raw_choice_outputs("{{ form.quarter }}", self.FIELDS), [])

    def test_ignores_error_lists(self):
        self.assertEqual(lint.raw_choice_outputs("<li>{{ errors.quarter }}</li>", self.FIELDS), [])

    def test_ignores_attribute_values(self):
        self.assertEqual(lint.raw_choice_outputs('<tr data-quarter="{{ e.quarter }}">', self.FIELDS), [])

    def test_ignores_non_choice_fields(self):
        self.assertEqual(lint.raw_choice_outputs("{{ e.title }}", self.FIELDS), [])

    def test_ignores_deliberate_code_display(self):
        self.assertEqual(lint.raw_choice_outputs("<code>{{ e.quarter }}</code>", self.FIELDS), [])


class ChoiceFieldNamesTests(SimpleTestCase):
    def test_ambiguous_names_are_excluded(self):
        names = choice_field_names()
        self.assertIn("quarter", names)  # اختيارات في كل النماذج التي تحمله
        for ambiguous in ("code", "source", "method"):
            self.assertNotIn(ambiguous, names, f"«{ambiguous}» حقل عادي في نموذج آخر؛ مطابقته بالاسم تنتج ضوضاء")

    def test_token_fields_are_included(self):
        names = choice_field_names()
        self.assertTrue({"classification", "circulation_scope"} <= names)


class SmallRulesTests(SimpleTestCase):
    def test_empty_th(self):
        self.assertEqual(lint.empty_th('<th scope="col"></th>\n<th scope="col">  </th>'), [1, 2])
        self.assertEqual(lint.empty_th('<th scope="col"><span class="sr-only">إجراءات</span></th>'), [])
        self.assertEqual(lint.empty_th('<th scope="col">الاسم</th>'), [])

    def test_native_date_input(self):
        self.assertEqual(lint.native_date_inputs('<input type="date" name="d">'), [1])
        self.assertEqual(lint.native_date_inputs('<input type="text" name="d">'), [])

    def test_native_date_widget_in_python(self):
        self.assertEqual(lint.native_date_widgets('w = forms.DateInput(attrs={"type": "date"})'), [1])
        self.assertEqual(lint.native_date_widgets('w = forms.DateInput()'), [])

    def test_form_in_cell(self):
        self.assertEqual(lint.form_in_cell("<table><tr>\n<td><form method=post></form></td></tr></table>"), [2])
        self.assertEqual(lint.form_in_cell("<table><tr><td>نص</td></tr></table><form></form>"), [])

    def test_raw_h1_only_for_pages_without_page_header(self):
        page = '{% extends "base.html" %}{% block content %}<h1>عنوان</h1>{% endblock %}'
        self.assertEqual(lint.raw_h1(page), [1])
        ok = '{% extends "base.html" %}{% block content %}{% include "components/page_header.html" %}<h1>x</h1>{% endblock %}'
        self.assertEqual(lint.raw_h1(ok), [])
        auth = '{% extends "base_auth.html" %}{% block content %}<h1>تسجيل الدخول</h1>{% endblock %}'
        self.assertEqual(lint.raw_h1(auth), [])

    def test_table_without_class(self):
        self.assertEqual(lint.table_without_class("<table>\n</table>"), [1])
        self.assertEqual(lint.table_without_class('<table class="table">'), [])

    def test_table_button_not_compact(self):
        cell = "<table><tr><td>{}</td></tr></table>"
        self.assertEqual(lint.table_button_not_compact(cell.format('<a class="btn" data-variant="outline" href="#">x</a>')), [1])
        self.assertEqual(lint.table_button_not_compact(cell.format('<button class="btn" data-variant="primary" data-size="lg">x</button>')), [1])
        self.assertEqual(lint.table_button_not_compact(cell.format('<a class="btn" data-variant="outline" data-size="sm" href="#">x</a>')), [])
        self.assertEqual(lint.table_button_not_compact(cell.format('<a class="btn" data-size="icon-sm" href="#">x</a>')), [])
        self.assertEqual(lint.table_button_not_compact('<div><a class="btn" href="#">x</a></div>'), [])
        self.assertEqual(lint.table_button_not_compact("<table><tr><th>{% if a %}<a class='x'>{% endif %}</th></tr></table>"), [])

    def test_button_without_variant(self):
        self.assertEqual(lint.button_without_variant('<a class="btn" href="#">x</a>'), [1])
        self.assertEqual(lint.button_without_variant('<button class="btn" data-variant="primary">x</button>'), [])
        self.assertEqual(lint.button_without_variant('<a class="btn uas-end" href="#">x</a>'), [1])
        self.assertEqual(lint.button_without_variant('<span class="uas-btn-spinner"></span>'), [])


TOKEN_FIELDS = {"classification", "circulation_scope"}  # رموز نصية حرّة (secret/limited_distribution) تُعرض بتسمية لا خاماً


# صفحات الأخطاء بلا هيكل عمداً (لا رأس ولا إجراءات)
ARCHETYPE_EXEMPT = {"core/403.html", "core/404.html", "core/_500.html"}


def choice_field_names():
    """أسماء حقول التعداد التي لا يلتبس اسمها بحقل عادي في نموذج آخر، لتقليل الضوضاء."""
    choice, plain = set(), set()
    for model in apps.get_models():
        for f in model._meta.concrete_fields:
            (choice if getattr(f, "choices", None) else plain).add(f.name)
    return (choice - plain) | TOKEN_FIELDS


def collect_lint():
    fields = choice_field_names()
    res = {k: {} for k in lint.RULES}

    def add(rule, path, hits):
        if hits:
            res[rule][rel(path)] = len(hits)

    for p in template_files():
        t = p.read_text(encoding="utf-8")
        name = p.relative_to(ROOT / "templates").as_posix() if (ROOT / "templates") in p.parents else p.name
        if name == GALLERY:
            continue
        is_component = "components" in p.parts or "layouts" in p.parts or p.name.startswith("_")
        add("translate_as_outside_block", p, lint.translate_as_outside_block(t))
        add("raw_choice_output", p, lint.raw_choice_outputs(t, fields))
        add("empty_th", p, lint.empty_th(t))
        add("native_date_input", p, lint.native_date_inputs(t))
        add("form_in_cell", p, lint.form_in_cell(t))
        add("table_without_class", p, lint.table_without_class(t))
        add("button_without_variant", p, lint.button_without_variant(t))
        add("button_invalid_variant", p, lint.button_invalid_variant(t))
        add("table_button_not_compact", p, lint.table_button_not_compact(t))
        add("nav_hardcoded_link", p, lint.nav_hardcoded_link(t))
        add("download_link_boosted", p, lint.download_link_boosted(t, DOWNLOAD_ROUTES))
        if name.startswith("accounts/") and p.stem in lint.AUTH_PAGES:
            add("auth_page_off_auth_layout", p, lint.auth_page_off_auth_layout(t))
        if not is_component and name not in ARCHETYPE_EXEMPT:
            add("page_without_archetype", p, lint.page_without_archetype(t))
        if not is_component:
            add("raw_h1", p, lint.raw_h1(t))
    for p in sorted((ROOT / "apps").rglob("forms.py")):
        add("native_date_widget", p, lint.native_date_widgets(p.read_text(encoding="utf-8")))
    return res


class TemplateLintRatchetTests(SimpleTestCase):
    def test_no_new_ui_violations(self):
        current = collect_lint()
        if os.environ.get("UPDATE_UI_BASELINE"):
            BASELINE.write_text(json.dumps(current, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            return
        base = json.loads(BASELINE.read_text(encoding="utf-8"))
        worse, better = [], []
        for rule in current.keys() | base.keys():
            cur, old = current.get(rule, {}), base.get(rule, {})
            for f in cur.keys() | old.keys():
                if cur.get(f, 0) > old.get(f, 0):
                    worse.append(f"{rule}: {f} ({old.get(f, 0)} ← {cur.get(f, 0)})")
                elif cur.get(f, 0) < old.get(f, 0):
                    better.append(f"{rule}: {f} ({old.get(f, 0)} → {cur.get(f, 0)})")
        self.assertFalse(worse, "مخالفات واجهة جديدة (انظر tasks/plan-ui-reimagine.md §1.3):\n" + "\n".join(sorted(worse)))
        self.assertFalse(better, "انخفضت المخالفات؛ حدّث الحد بتشغيل UPDATE_UI_BASELINE=1:\n" + "\n".join(sorted(better)))
