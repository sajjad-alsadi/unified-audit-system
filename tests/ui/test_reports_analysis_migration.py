"""ترحيل صفحات التقارير والتحليل إلى الهياكل (P4-و، tasks/plan-ui-page-migration.md §2).

لوحة المؤشرات وحزمة الإدارة في `layouts/dashboard.html` (مرشحات ← بطاقات ← لوحات)، ولوحة الاستيراد وتبادل الأدوار
في `layouts/list.html`، ودفعة الاستيراد في `layouts/detail.html`. **نماذج الإجراءات وبواباتها حرفية**:
الترحيل عرض لا صلاحيات (الاستيراد والتوزيع يبقيان خلف `report.import_run` و`report.distribute` في الـviews).
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2] / "templates"

# القالب ← (الهيكل، الفتحة الرئيسية، ما يجب أن يبقى فيه حرفياً)
PAGES = {
    "reports/kpi_dashboard.html": ("dashboard", "kpis", [
        "reports:management_pack", "'report.distribute'", "reports:kpi_export", 'hx-boost="false"',
        "components/kpi_card.html", "charts.performance_bars|safe", "charts.high_severity_trend|safe", "charts.periodic_monthly|safe",
        'aria-current="true"',
    ]),
    "reports/management_pack.html": ("dashboard", "kpis", [
        "reports:management_pack_generate", "{% csrf_token %}", 'name="year"', "{% date_input", "data-loading",
        "reports:report_detail", "reports:kpi_dashboard", "components/kpi_card.html",
    ]),
    "reports/import_dashboard.html": ("list", "results", [
        "reports:import_upload", 'enctype="multipart/form-data"', 'accept=".xlsx,.csv"', 'name="source_file"',
        "{% csrf_token %}", "reports:import_batch",
    ]),
    "reports/role_exchange.html": ("list", "results", ["?year=", "reports:list", "row.lead_supervisor.full_name"]),
    "reports/import_batch.html": ("detail", "detail_main", [
        "reports:import_commit", "reports:import_reject", "data-confirm", "{% csrf_token %}",
        "components/pager.html", "reports:import_dashboard", 'batch.state == "previewed"',
    ]),
}


class ReportsAnalysisMigrationTests(SimpleTestCase):
    def text(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_every_page_extends_its_archetype(self):
        for rel, (layout, _slot, _needles) in PAGES.items():
            with self.subTest(template=rel):
                self.assertRegex(self.text(rel), rf'\{{%\s*extends\s+"layouts/{layout}\.html"\s*%\}}')

    def test_title_comes_from_the_archetype_slot_not_a_raw_h1_or_header_include(self):
        for rel, (_layout, slot, _needles) in PAGES.items():
            with self.subTest(template=rel):
                text = self.text(rel)
                self.assertIn("{% block page_title %}", text)
                self.assertIn("{% block " + slot + " %}", text)
                for forbidden in ("<h1", "components/page_header.html", "{% block content %}"):
                    self.assertNotIn(forbidden, text, forbidden)

    def test_nothing_is_rendered_outside_a_block(self):
        for rel in PAGES:
            with self.subTest(template=rel):
                stripped = re.sub(r"\{%\s*block\s+(\w+)\s*%\}.*?\{%\s*endblock(?:\s+\w+)?\s*%\}", "", self.text(rel), flags=re.S)
                stripped = re.sub(r"\{%\s*(extends|load)\b[^%]*%\}|\{#.*?#\}", "", stripped, flags=re.S)
                self.assertEqual(stripped.strip(), "", f"محتوى خارج الفتحات: {stripped.strip()[:80]}")

    def test_action_forms_and_their_gates_are_preserved_verbatim(self):
        for rel, (_layout, _slot, needles) in PAGES.items():
            with self.subTest(template=rel):
                text = self.text(rel)
                for needle in needles:
                    self.assertIn(needle, text, needle)
                posts = len(re.findall(r'<form[^>]*method="post"', text))
                self.assertEqual(text.count("{% csrf_token %}"), posts, "نموذج POST بلا csrf")

    def test_kpi_groups_keep_their_headings_outside_the_layout_grid(self):
        """الهيكل يلفّ فتحة `kpis` بشبكة `.uas-kpis`؛ فعناوين المجموعات تبقى خارجها (في المرشحات/اللوحات) لا داخلها."""
        for rel in ("reports/kpi_dashboard.html", "reports/management_pack.html"):
            with self.subTest(template=rel):
                kpis = re.search(r"\{% block kpis %\}(.*?)\{% endblock %\}", self.text(rel), re.S).group(1)
                self.assertNotIn("<h2", kpis)
