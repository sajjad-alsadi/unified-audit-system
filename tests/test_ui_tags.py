from django import template
from django.template import Context, Template
from django.test import TestCase
from django.utils import translation

from apps.core.templatetags import ui
from tests.base import make_user


class _Paginator:
    def __init__(self, num_pages):
        self.num_pages = num_pages


class _Obj:
    def __init__(self, name_ar="", name_en="", title_ar="", title_en=""):
        self.name_ar = name_ar
        self.name_en = name_en
        self.title_ar = title_ar
        self.title_en = title_en


class RiskBadgeTests(TestCase):
    def test_known_level_renders_variant_and_label(self):
        with translation.override("ar"):
            html = ui.risk_badge("very_low")
        self.assertIn('uas-risk--very-low', html)
        self.assertIn("منخفض جداً", html)

    def test_unknown_level_is_empty(self):
        self.assertEqual(ui.risk_badge("unknown"), "")

    def test_file_name_keeps_the_extension_after_its_digits(self):
        for name, expected in (
            ("scan-1.pdf", '<bdi><bdi dir="ltr">scan-1.pdf</bdi></bdi>'),
            ("كشف 2026.xlsx", '<bdi>كشف <bdi dir="ltr">2026.xlsx</bdi></bdi>'),
            ("كشف-2026 Q1.xlsx", '<bdi>كشف-<bdi dir="ltr">2026 Q1.xlsx</bdi></bdi>'),
            ("تقرير (1).pdf", '<bdi>تقرير <bdi dir="ltr">(1).pdf</bdi></bdi>'),
            ("تقرير ((1)).pdf", "<bdi>تقرير ((1)).pdf</bdi>"),
            ("(كشف 1).pdf", "<bdi>(كشف 1).pdf</bdi>"),
            ("كشف.xlsx", "<bdi>كشف.xlsx</bdi>"),
            ("بلا امتداد", "<bdi>بلا امتداد</bdi>"),
            ("a<b>&.pdf", '<bdi><bdi dir="ltr">a&lt;b&gt;&amp;.pdf</bdi></bdi>'),
        ):
            with self.subTest(name):
                self.assertHTMLEqual(Template("{% load ui %}{{ name|file_name }}").render(Context({"name": name})), expected)

    def test_bdi_wraps_value(self):
        self.assertEqual(ui.bdi("2026/12/09"), "<bdi>2026/12/09</bdi>")


class PageWindowTests(TestCase):
    def test_middle_page_has_leading_and_trailing_gaps(self):
        window = ui.page_window(_Paginator(10), 5)
        self.assertEqual(window[0], 1)
        self.assertEqual(window[-1], 10)
        self.assertIn(None, window)
        self.assertIn(5, window)

    def test_first_page_no_leading_gap(self):
        window = ui.page_window(_Paginator(10), 1)
        self.assertEqual(window[0], 1)
        self.assertNotIn(None, window[:3])

    def test_last_page_no_trailing_gap(self):
        window = ui.page_window(_Paginator(10), 10)
        self.assertEqual(window[-1], 10)
        self.assertNotIn(None, window[-3:])

    def test_single_page_window(self):
        self.assertEqual(ui.page_window(_Paginator(1), 1), [1])


class DisplayNameTests(TestCase):
    def test_none_is_empty(self):
        self.assertEqual(ui.display_name(None), "")

    def test_english_uses_name_en(self):
        with translation.override("en"):
            self.assertEqual(ui.display_name(_Obj(name_ar="عربي", name_en="English")), "English")

    def test_english_falls_back_to_arabic(self):
        with translation.override("en"):
            self.assertEqual(ui.display_name(_Obj(name_ar="عربي")), "عربي")

    def test_english_uses_title_en(self):
        with translation.override("en"):
            self.assertEqual(ui.display_name(_Obj(title_ar="عنوان", title_en="Title")), "Title")

    def test_arabic_prefers_name_ar(self):
        with translation.override("ar"):
            self.assertEqual(ui.display_name(_Obj(name_ar="عربي", name_en="English")), "عربي")


class LookupTests(TestCase):
    def test_mapping_lookup(self):
        self.assertEqual(ui.lookup({"a": 1}, "a"), 1)
        self.assertEqual(ui.lookup({"a": 1}, "missing"), "")

    def test_non_mapping_is_empty(self):
        self.assertEqual(ui.lookup("not-a-dict", "a"), "")


class StatusBadgeTests(TestCase):
    def test_known_variant(self):
        html = ui.status_badge("approved", "معتمدة")
        self.assertIn('data-variant="primary"', html)
        self.assertIn("معتمدة", html)

    def test_unknown_variant_is_secondary(self):
        html = ui.status_badge("no_such_status", "حالة")
        self.assertIn('data-variant="secondary"', html)


class _FakeBoundField:
    def __init__(self, errors=(), help_text="", hint=None):
        from django import forms

        self.field = forms.CharField(help_text=help_text)
        self.errors = errors
        self._hint = hint

    @property
    def id_for_label(self):
        return "id_title"


class FieldTagTests(TestCase):
    def test_described_by_includes_helptext_hint_and_error(self):
        bound = _FakeBoundField(errors=["خطأ"], help_text="مساعدة")
        context = ui.field(bound, hint="تلميح")
        self.assertEqual(context["hint"], "تلميح")
        self.assertEqual(
            bound.field.widget.attrs["aria-describedby"],
            "id_title_helptext id_title_hint id_title_error",
        )

    def test_no_extras_leaves_attrs_untouched(self):
        bound = _FakeBoundField()
        ui.field(bound)
        self.assertNotIn("aria-describedby", bound.field.widget.attrs)


class SortHeaderTests(TestCase):
    def _call(self, query, field="created_at"):
        request = type("R", (), {"GET": query})()
        return ui.sort_header(Context({"request": request}), field, "عنوان")

    def test_without_request_is_plain_th(self):
        html = ui.sort_header(Context(), "created_at", "عنوان")
        self.assertIn("<th", html)
        self.assertNotIn("aria-sort", html)

    def test_inactive_is_ascending_link(self):
        from django.http import QueryDict

        html = self._call(QueryDict(""), field="created_at")
        self.assertIn("dir=asc", html)
        self.assertNotIn("aria-sort", html)

    def test_active_asc_switches_to_descending(self):
        from django.http import QueryDict

        query = QueryDict("sort=created_at&dir=asc")
        html = self._call(query)
        self.assertIn('aria-sort="ascending"', html)
        self.assertIn("dir=desc", html)
        self.assertIn("▲", html)

    def test_active_desc_shows_ascending_arrow(self):
        from django.http import QueryDict

        query = QueryDict("sort=created_at&dir=desc")
        html = self._call(query)
        self.assertIn('aria-sort="descending"', html)
        self.assertIn("dir=asc", html)
        self.assertIn("▼", html)


class FiltersTagTests(TestCase):
    def _render(self, tag_text):
        return Template("{% load ui %}" + tag_text).render(Context({}))

    def test_basic_form(self):
        html = self._render('{% filters %}<input>{% endfilters %}')
        self.assertIn('class="uas-filters"', html)
        self.assertIn("<input>", html)

    def test_unknown_option_raises(self):
        with self.assertRaises(template.TemplateSyntaxError):
            self._render('{% filters bogus=1 %}{% endfilters %}')

    def test_hx_target_without_hx_get_raises(self):
        with self.assertRaises(template.TemplateSyntaxError):
            self._render('{% filters hx_target="#x" %}{% endfilters %}')

    def test_htmx_attrs_rendered(self):
        html = self._render('{% filters hx_get="/x" hx_target="#list" %}<input>{% endfilters %}')
        self.assertIn('hx-get="/x"', html)
        self.assertIn('hx-target="#list"', html)
        self.assertIn(ui.FiltersNode.DEFAULT_TRIGGER, html)
        self.assertIn('hx-swap="innerHTML"', html)
