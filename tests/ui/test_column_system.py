"""نظام أعمدة الجداول (P1-ج، tasks/plan-ui-foundation.md): أصناف col-* على الرؤوس والخلايا، ووسم sort_header يحملها."""
import re

from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase


class SortHeaderClassTests(SimpleTestCase):
    def render(self, tpl, path="/x/?page=3&q=a"):
        request = RequestFactory().get(path)
        return Template("{% load ui %}" + tpl).render(Context({"request": request}))

    def test_class_is_added_to_the_header(self):
        html = self.render('{% sort_header "created_at" "التاريخ" cls="col-date" %}')
        self.assertIn('<th scope="col" class="col-date">', html)

    def test_class_is_kept_with_the_active_sort_state(self):
        html = self.render('{% sort_header "created_at" "التاريخ" cls="col-date" %}', "/x/?sort=created_at&dir=asc")
        self.assertIn('class="col-date"', html)
        self.assertIn('aria-sort="ascending"', html)

    def test_without_a_class_the_markup_is_unchanged(self):
        html = self.render('{% sort_header "created_at" "التاريخ" %}')
        self.assertIn('<th scope="col">', html)
        self.assertNotIn("class=", html.split("<a")[0])

    def test_class_is_kept_without_a_request(self):
        html = Template('{% load ui %}{% sort_header "f" "x" cls="col-id" %}').render(Context({}))
        self.assertIn('<th scope="col" class="col-id">x</th>', html)


class ColumnSystemCssTests(SimpleTestCase):
    CSS = (__import__("pathlib").Path(__file__).resolve().parents[2] / "static/css/app.css").read_text(encoding="utf-8")

    def test_one_flexible_text_column_absorbs_the_surplus_and_other_columns_fit_their_content(self):
        self.assertRegex(self.CSS, r"\.uas-tablewrap table :is\(\.col-id,\.col-date,\.col-num,\.col-status,\.col-actions\)\{width:1%;white-space:nowrap\}")
        self.assertIn(".uas-tablewrap table .col-text ~ .col-text{width:1%;white-space:nowrap}", self.CSS)
        self.assertIn(".uas-tablewrap table .col-long{width:auto;white-space:normal;max-width:40ch;overflow-wrap:anywhere}", self.CSS)

    def test_tables_fill_their_card_so_no_empty_space_is_left(self):
        self.assertIn(".uas-tablewrap table{width:100%}", self.CSS)
        self.assertIn(".uas-tablewrap table .col-text{max-width:40ch;overflow-wrap:anywhere}", self.CSS)

    def test_table_wrapper_is_the_positioning_context_so_absolute_children_are_clipped(self):
        # نص sr-only مطلق خارج حاوية التمرير كان يوسّع الصفحة كلها (page_overflow_x)
        self.assertRegex(self.CSS, r"\.uas-tablewrap\{position:relative;overflow-x:auto")

    def test_cards_mode_restores_wrapping_on_mobile(self):
        # خلايا بطاقات الجوال تملأ سطر البطاقة (ملاحظة مراجعة الـPR على `7e08683`): التصفير يشمل كل أصناف الأعمدة
        # (ومنها col-text وcol-long) بأولوية تساوي أعلى قواعد سطح المكتب (`.col-text ~ .col-text`) ويليها في الملف
        rule = re.search(r"@media\(max-width:640px\)\{\.uas-tablewrap table\.uas-cards :is\(([^)]*)\)\{([^}]*)\}", self.CSS)
        self.assertIsNotNone(rule, "قاعدة تصفير عرض الخلايا في بطاقات الجوال")
        for cls in (".col-id", ".col-date", ".col-num", ".col-status", ".col-actions", ".col-text", ".col-long"):
            self.assertIn(cls, rule.group(1), cls)
        for decl in ("width:auto", "max-width:none", "white-space:normal"):
            self.assertIn(decl, rule.group(2), decl)

    def test_wide_tables_scroll_with_a_sticky_actions_column_and_edge_shadows(self):
        self.assertRegex(self.CSS, r"\.uas-tablewrap table \.col-actions\{position:sticky;inset-inline-end:0")
        self.assertRegex(self.CSS, r"\.uas-tablewrap\{background:linear-gradient\(to right")

    def test_text_wraps_by_default_because_basecoat_makes_every_td_nowrap(self):
        # td{white-space:nowrap} من Basecoat كان يمنع أي التفاف نصي فتتمرّر الجداول وتتراكب الخلايا
        self.assertIn(".uas-tablewrap table :is(th,td){padding-inline:var(--space-3);white-space:normal}", self.CSS)


class FilterCheckboxCssTests(SimpleTestCase):
    CSS = ColumnSystemCssTests.CSS

    def test_filter_checkbox_does_not_inherit_the_select_arrow_padding(self):
        # .uas-filters input{padding-inline-end} (سهم القائمة) كان يدفع خانة «المتأخرة فقط» بعيداً عن نصها
        self.assertIn(".uas-filters label.uas-check input{width:auto;padding:0}", self.CSS)

