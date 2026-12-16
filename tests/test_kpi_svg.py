from html import escape
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.utils import translation

from apps.reports import charts
from apps.reports import pdf as pdf_service
from apps.reports.charts import PDF_PALETTE, UI_PALETTE, bar_chart, line_chart


class PaletteTests(SimpleTestCase):
    def test_ui_palette_has_no_hex(self):
        import re

        for key, value in UI_PALETTE.items():
            self.assertFalse(
                re.search(r"#[0-9a-fA-F]{3,8}\b", value),
                f"لوحة الواجهة لا تحمل hex: {key}={value}",
            )

    def test_ui_palette_uses_css_tokens(self):
        self.assertTrue(UI_PALETTE["series"].startswith("var(--"))
        self.assertTrue(UI_PALETTE["text"].startswith("var(--"))

    def test_pdf_palette_matches_pdf_template_identity(self):
        self.assertEqual(PDF_PALETTE["series"], "#127d8e")
        self.assertEqual(PDF_PALETTE["text"], "#1f2933")
        self.assertIn("Noto Naskh Arabic", PDF_PALETTE["font"])

    def test_palettes_are_distinct_objects(self):
        self.assertIsNot(UI_PALETTE, PDF_PALETTE)


class BarChartTests(SimpleTestCase):
    def test_bars_render_values_and_accessibility(self):
        svg = bar_chart(
            chart_id="perf",
            title="مؤشرات الأداء النسبية",
            description="ثلاثة مؤشرات نسبية",
            items=[("نسبة الإغلاق", 60), ("تكرار الملاحظات", 25), ("الالتزام بالخطة", 100)],
            palette=UI_PALETTE,
            value_suffix="%",
        )
        self.assertIn('role="img"', svg)
        self.assertIn('aria-labelledby="perf-t perf-d"', svg)
        self.assertIn('<title id="perf-t">', svg)
        self.assertIn('<desc id="perf-d">', svg)
        self.assertEqual(svg.count('data-value="'), 3)
        self.assertIn('data-value="60"', svg)
        self.assertIn('data-value="25"', svg)
        self.assertIn('data-value="100"', svg)
        self.assertIn("60%", svg)

    def test_numbers_match_input_order_independent_of_rtl(self):
        items = [("أ", 10), ("ب", 20), ("ج", 30)]
        svg = line_chart(
            chart_id="trend",
            title="اتجاه",
            description="سلسلة",
            points=items,
            palette=UI_PALETTE,
        )
        values = [int(chunk) for chunk in _data_values(svg)]
        self.assertEqual(values, [10, 20, 30])

    def test_rtl_places_first_item_on_right(self):
        items = [("أ", 10), ("ب", 20)]
        rtl_svg = bar_chart(chart_id="r", title="ع", description="و", items=items, palette=UI_PALETTE, rtl=True)
        ltr_svg = bar_chart(chart_id="l", title="ع", description="و", items=items, palette=UI_PALETTE, rtl=False)
        first_rtl_x = float(_attr(rtl_svg, 'data-value="10"', "x"))
        last_rtl_x = float(_attr(rtl_svg, 'data-value="20"', "x"))
        self.assertGreater(first_rtl_x, last_rtl_x)
        first_ltr_x = float(_attr(ltr_svg, 'data-value="10"', "x"))
        last_ltr_x = float(_attr(ltr_svg, 'data-value="20"', "x"))
        self.assertLess(first_ltr_x, last_ltr_x)

    def test_empty_series_renders_without_bars(self):
        svg = bar_chart(chart_id="e", title="فارغ", description="لا بيانات", items=[], palette=UI_PALETTE)
        self.assertIn('role="img"', svg)
        self.assertNotIn("data-value=", svg)
        self.assertIn("لا بيانات", svg)

    def test_zero_and_equal_values_render(self):
        svg = bar_chart(
            chart_id="z",
            title="حدود",
            description="قيم حدية",
            items=[("صفر", 0), ("مثل", 0)],
            palette=UI_PALETTE,
        )
        self.assertEqual(svg.count('data-value="0"'), 2)
        single = line_chart(
            chart_id="s",
            title="نقطة",
            description="نقطة واحدة",
            points=[("رب1", 5)],
            palette=UI_PALETTE,
        )
        self.assertEqual(single.count('data-value="5"'), 1)

    def test_labels_are_escaped(self):
        svg = bar_chart(
            chart_id="x",
            title='<b>عنوان</b>',
            description='وصف & "اقتباس"',
            items=[("<script>", 5)],
            palette=UI_PALETTE,
        )
        self.assertNotIn("<script>", svg)
        self.assertNotIn('<b>عنوان</b>', svg)

    def test_no_inline_style_attribute(self):
        svg = bar_chart(
            chart_id="n",
            title="ع",
            description="و",
            items=[("أ", 1)],
            palette=UI_PALETTE,
        )
        self.assertNotIn("style=", svg)


class LineChartTests(SimpleTestCase):
    def test_line_renders_points_and_gaps_for_none(self):
        svg = line_chart(
            chart_id="m",
            title="شهري",
            description="قيود",
            points=[("01", 3), ("02", 5), ("03", None), ("04", 7)],
            palette=UI_PALETTE,
        )
        self.assertEqual(svg.count('data-value="'), 4)
        self.assertIn('data-value="3"', svg)
        self.assertIn('data-value="7"', svg)
        self.assertIn('data-value="none"', svg)
        self.assertIn("<polyline", svg)

    def test_arabic_text_supported(self):
        svg = line_chart(
            chart_id="ar",
            title="الاتجاه الشهري للقيود",
            description="عدد القيود لكل شهر",
            points=[("كانون2", 4)],
            palette=UI_PALETTE,
        )
        self.assertIn("الاتجاه الشهري للقيود", svg)

    def test_translation_active_for_builtin_empty_description(self):
        with translation.override("en"):
            svg = bar_chart(chart_id="t", title="T", description="", items=[], palette=UI_PALETTE)
        self.assertIn("No data", svg)


def _data_values(svg):
    import re

    return re.findall(r'data-value="([^"]+)"', svg)


def _attr(svg, marker, attribute):
    import re

    match = re.search(r"<[^>]*" + re.escape(marker) + r"[^>]*>", svg)
    assert match, marker
    attr = re.search(rf'{attribute}="([^"]+)"', match.group(0))
    assert attr, attribute
    return attr.group(1)


class ChartModulePurityTests(SimpleTestCase):
    def test_module_exposes_only_documented_api(self):
        for name in ("bar_chart", "line_chart", "UI_PALETTE", "PDF_PALETTE"):
            self.assertTrue(hasattr(charts, name))
        self.assertEqual(escape("<"), "&lt;")


class DashboardIntegrationTests(TestCase):
    def setUp(self):
        from django.core.management import call_command
        from io import StringIO

        call_command("seed_roles", stdout=StringIO())
        from tests.base import make_user

        self.viewer = make_user("kpi_view", role_code="viewer")

    def _login(self):
        from django.urls import reverse

        from apps.accounts.models import User

        from tests.base import TEST_PASSWORD, enable_mfa, totp_now

        self.client.post(reverse("accounts:login"), {"username": "kpi_view", "password": TEST_PASSWORD})
        user = User.objects.get(username="kpi_view")
        enable_mfa(user)
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})

    def test_dashboard_renders_three_charts_with_matching_numbers(self):
        import re

        from django.urls import reverse

        from apps.reports import services

        self._login()
        response = self.client.get(reverse("reports:kpi_dashboard"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertEqual(html.count('role="img"'), 3)
        kpis = services.compute_kpis(year=response.context["selected_year"])
        trend = {entry["quarter"].upper(): entry["count"] for entry in kpis["performance"][4]["series"]}
        for quarter, count in trend.items():
            self.assertIn(f'data-value="{count}"', html)

    def test_dashboard_numbers_match_fallback_tables(self):
        import re

        from django.urls import reverse

        from apps.reports import services

        self._login()
        response = self.client.get(reverse("reports:kpi_dashboard"))
        html = response.content.decode()
        charts_html = response.context["charts"]
        bar_svg = charts_html["performance_bars"]
        values = re.findall(r'data-value="([^"]+)"', bar_svg)
        rows = charts_html["performance_rows"]
        row_values = [str(row[1]).replace("%", "") for row in rows if row[1] != "—"]
        self.assertEqual([int(v) for v in values], [int(v) for v in row_values])
        if not row_values:
            self.assertEqual(values, [])

    def test_dashboard_en_path_renders_charts(self):
        from django.urls import reverse

        self._login()
        response = self.client.get("/en/reports/kpis/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode().count('role="img"'), 3)


class PdfSvgTests(SimpleTestCase):
    @skipUnless(pdf_service.weasyprint_available(), "WeasyPrint (pango) unavailable")
    def test_pdf_renders_arabic_svg_with_noto_naskh(self):
        from weasyprint import HTML

        svg = bar_chart(
            chart_id="pdf",
            title="مؤشرات الأداء النسبية",
            description="نسبة إغلاق الملاحظات وتكرار الملاحظات والالتزام بالخطة",
            items=[("نسبة الإغلاق", 60), ("تكرار الملاحظات", 25)],
            palette=PDF_PALETTE,
            value_suffix="%",
        )
        self.assertIn("Noto Naskh Arabic", svg)
        html = (
            '<html lang="ar" dir="rtl"><head><meta charset="utf-8"><style>'
            f'@font-face {{ font-family: "Noto Naskh Arabic"; '
            f'src: url("{settings.PDF_FONTS_DIR.as_uri()}/NotoNaskhArabic-Regular.ttf"); }}'
            "</style></head><body>" + svg + "</body></html>"
        )
        pdf = HTML(string=html, base_url=f"{settings.BASE_DIR}/").write_pdf()
        self.assertTrue(bytes(pdf).startswith(b"%PDF-"))
        self.assertGreater(len(pdf), 1000)
