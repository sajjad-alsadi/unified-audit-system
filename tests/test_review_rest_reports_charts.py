"""م-42: رسوم حزمة الإدارة تُطبع رسوماً في PDF لا نصاً مهرَّباً، مع بقاء مدخلاتها مهرَّبة."""
from django.template.loader import render_to_string
from django.utils.safestring import SafeData

from apps.reports import management_pack
from apps.reports.charts import PDF_PALETTE, bar_chart, line_chart
from tests import test_reports as reports_tests


class ChartSafetyTests(reports_tests.ReportsBase):
    def test_chart_builders_return_safe_markup_with_escaped_inputs(self):
        bars = bar_chart(
            chart_id="c1",
            title="<b>t</b>",
            description="d",
            items=[("<script>x</script>", 5)],
            palette=PDF_PALETTE,
        )
        line = line_chart(chart_id="c2", title="t", description="d", points=[("q1", 1)], palette=PDF_PALETTE)
        self.assertIsInstance(bars, SafeData)
        self.assertIsInstance(line, SafeData)
        self.assertNotIn("<script>", bars)
        self.assertIn("&lt;script&gt;", bars)
        self.assertNotIn("<b>", bars)

    def test_management_pack_pdf_template_embeds_svg_not_escaped_text(self):
        html = render_to_string("reports/management_pack_pdf.html", management_pack.build_pack_context(year=2026))
        self.assertIn("<svg", html)
        self.assertNotIn("&lt;svg", html)
