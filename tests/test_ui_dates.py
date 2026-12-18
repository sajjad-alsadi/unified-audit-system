"""مكوّن التاريخ المحلي (P2-أ، tasks/plan-ui-auth-forms.md §2.2): الإدخال والعرض `yyyy/mm/dd` بأرقام لاتينية (PRD F5).

الضابط الحقيقي خادمي: قائمة صيغ مغلقة (`yyyy/mm/dd` وISO فقط، فلا `mm/dd/yyyy` الأمريكية الملتبسة التي تقبلها إعدادات Django الافتراضية)،
وفشل مغلق: ما لا يطابق صيغة يُرفض ولا يُخمَّن. القناع في المتصفح تجميلي فقط.
"""
from datetime import date

from django import forms
from django.test import RequestFactory, SimpleTestCase
from django.utils import formats, translation

from apps.core.parsing import clean_date_range, parse_ui_date
from apps.core.widgets import UasDateInput


class ParseUiDateTests(SimpleTestCase):
    def test_accepts_the_display_format_and_iso(self):
        self.assertEqual(parse_ui_date("2026/12/18"), date(2026, 12, 18))
        self.assertEqual(parse_ui_date("2026-12-18"), date(2026, 12, 18))
        self.assertEqual(parse_ui_date("  2026/12/18 "), date(2026, 12, 18))

    def test_accepts_arabic_indic_and_persian_digits(self):
        self.assertEqual(parse_ui_date("٢٠٢٦/١٢/١٨"), date(2026, 12, 18))
        self.assertEqual(parse_ui_date("۲۰۲۶/۱۲/۱۸"), date(2026, 12, 18))
        self.assertEqual(parse_ui_date("٢٠٢٦-١٢-١٨"), date(2026, 12, 18))

    def test_rejects_everything_else_fail_closed(self):
        for raw in ("12/18/2026", "18/12/2026", "2026/13/01", "2026/02/30", "2026/12/32", "٢٠٢٦/١٣/٠١",
                    "2026-12-18T00:00", "20261218", "abc", "", None, "99999/01/01", "2026/12/18/1", "2026//18"):
            self.assertIsNone(parse_ui_date(raw), repr(raw))

    def test_rejects_non_string_input(self):
        for raw in (20261218, 1.5, ["2026/12/18"], date(2026, 12, 18)):
            self.assertIsNone(parse_ui_date(raw), repr(raw))


class ProjectDateFormatsTests(SimpleTestCase):
    def test_input_formats_are_a_closed_list_in_both_languages(self):
        for lang in ("ar", "en"):
            with translation.override(lang):
                self.assertEqual(formats.get_format("DATE_INPUT_FORMATS"), ["%Y/%m/%d", "%Y-%m-%d"], lang)


class UasDateInputTests(SimpleTestCase):
    def render(self, value=None, **attrs):
        return UasDateInput(attrs=attrs).render("when", value, attrs={"id": "id_when"})

    def test_renders_a_latin_ltr_text_input_not_the_native_date_picker(self):
        html = self.render(date(2026, 12, 18))
        self.assertIn('type="text"', html)
        self.assertNotIn('type="date"', html)
        for fragment in ('dir="ltr"', 'inputmode="numeric"', 'placeholder="yyyy/mm/dd"', "data-date", 'maxlength="10"', 'value="2026/12/18"'):
            self.assertIn(fragment, html)

    def test_renders_the_same_in_english(self):
        with translation.override("en"):
            self.assertIn('value="2026/12/18"', self.render(date(2026, 12, 18)))

    def test_form_field_value_from_post_normalizes_digits(self):
        w = UasDateInput()
        self.assertEqual(w.value_from_datadict({"when": "٢٠٢٦/١٢/١٨"}, {}, "when"), "2026/12/18")
        self.assertEqual(w.value_from_datadict({"when": "2026/12/18"}, {}, "when"), "2026/12/18")
        self.assertIsNone(w.value_from_datadict({}, {}, "when"))


class DateFormFieldTests(SimpleTestCase):
    class F(forms.Form):
        when = forms.DateField(widget=UasDateInput())

    def clean(self, raw):
        form = self.F({"when": raw})
        return form.cleaned_data["when"] if form.is_valid() else None

    def test_accepts_both_formats_and_arabic_digits(self):
        for lang in ("ar", "en"):
            with translation.override(lang):
                for raw in ("2026/12/18", "2026-12-18", "٢٠٢٦/١٢/١٨"):
                    self.assertEqual(self.clean(raw), date(2026, 12, 18), (lang, raw))

    def test_rejects_the_ambiguous_us_format_and_invalid_dates(self):
        for raw in ("12/18/2026", "2026/13/01", "2026/02/30", "18 Dec 2026"):
            self.assertIsNone(self.clean(raw), raw)


class CleanDateRangeTests(SimpleTestCase):
    def rng(self, **params):
        return clean_date_range(RequestFactory().get("/", params))

    def test_filters_accept_the_display_format_iso_and_arabic_digits(self):
        self.assertEqual(self.rng(**{"from": "2026/01/05", "to": "2026-02-06"})[:2], (date(2026, 1, 5), date(2026, 2, 6)))
        self.assertEqual(self.rng(**{"from": "٢٠٢٦/٠١/٠٥"})[0], date(2026, 1, 5))

    def test_invalid_filter_is_ignored_with_a_message(self):
        d_from, d_to, error = self.rng(**{"from": "12/18/2026"})
        self.assertIsNone(d_from)
        self.assertTrue(error)


class DateInputTagTests(SimpleTestCase):
    """وسم `{% date_input %}` للقوالب اليدوية (المرشحات): المصدر الوحيد لسمات الحقل هو الأداة نفسها."""

    def render(self, tpl, **ctx):
        from django.template import Context, Template

        return Template("{% load ui %}" + tpl).render(Context(ctx))

    def test_renders_the_component_with_the_value_in_display_format(self):
        html = self.render('{% date_input "from" value="2026-12-18" %}')
        for fragment in ('type="text"', 'name="from"', 'value="2026/12/18"', "data-date", 'dir="ltr"', 'placeholder="yyyy/mm/dd"'):
            self.assertIn(fragment, html)
        self.assertNotIn('type="date"', html)

    def test_accepts_the_value_from_the_context_in_either_format(self):
        self.assertIn('value="2026/01/05"', self.render('{% date_input "from" value=raw %}', raw="٢٠٢٦/٠١/٠٥"))

    def test_invalid_input_is_shown_escaped_not_dropped_or_trusted(self):
        html = self.render('{% date_input "from" value=raw %}', raw='<b onmouseover=x>')
        self.assertIn("&lt;b onmouseover=x&gt;", html)
        self.assertNotIn("<b onmouseover", html)

    def test_empty_value_has_no_value_attribute_and_id_and_required_pass_through(self):
        html = self.render('{% date_input "d" id="id_d" required=True %}')
        self.assertNotIn("value=", html)
        self.assertIn('id="id_d"', html)
        self.assertIn("required", html)


class DateComponentCssTests(SimpleTestCase):
    """أثران كشفتهما المصفوفة بعد المكوّن: حقل التاريخ داخل المرشحات بلا إطار، وزر التقويم أصغر من 44px على الجوال."""

    CSS = (__import__("pathlib").Path(__file__).resolve().parents[1] / "static/css/app.css").read_text(encoding="utf-8")

    def test_filter_date_input_inside_the_wrapper_gets_the_filter_border(self):
        rule = next(r for r in self.CSS.split("\n") if ".uas-filters label>select" in r and "border:1px solid" in r)
        self.assertIn(".uas-filters .uas-date>input", rule)

    def test_calendar_button_meets_the_touch_target_on_mobile(self):
        import re

        rule = re.search(r"@media\(max-width:640px\)\{[^}]*\.uas-date__btn\{([^}]*)\}", self.CSS)
        self.assertIsNotNone(rule)
        self.assertIn("width:var(--touch-min)", rule.group(1))
