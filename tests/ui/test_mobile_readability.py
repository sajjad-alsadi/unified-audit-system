"""عيوب قراءة على الجوال كشفتها المراجعة البصرية للمرحلة الختامية (فحص `clipped_text` في المصفوفة G4).

كلها قديمة منذ خط الأساس P0 لا انحدار من P4:
- جدول «التوزيع حسب نوع المعاملة» (5 أعمدة) يضيق عموده المرن إلى حرف في السطر؛ علاجه ما اعتمده النظام لكل جدول عريض: بطاقات الجوال.
- رسوم SVG بعرض ثابت 480 تُقصّ في بطاقة أضيق منه.
- قيمة طويلة (بصمة SHA) في قائمة التعريف توسّع المسار الثاني فتُقصّ عند حافة البطاقة.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]
CSS = (ROOT / "static/css/app.css").read_text(encoding="utf-8")
KPI = (ROOT / "templates/reports/kpi_dashboard.html").read_text(encoding="utf-8")


class MobileReadabilityTests(SimpleTestCase):
    def test_transaction_type_table_is_a_card_table_on_mobile_with_a_label_per_cell(self):
        table = re.search(r'<table class="([^"]*)">(<caption[^>]*>[^<]*مؤشرات المعاملات حسب النوع[^<]*</caption>.*?)</table>', KPI, re.S)
        self.assertIsNotNone(table, "جدول التوزيع حسب نوع المعاملة")
        self.assertIn("uas-cards", table.group(1).split())
        body = re.search(r"<tbody>(.*?)</tbody>", table.group(2), re.S).group(1)
        cells = re.findall(r"<td\b([^>]*)>", body)
        self.assertEqual(len(cells), 5, "خمس خلايا في الصف")
        for attrs in cells:
            self.assertIn("data-label=", attrs)

    def test_chart_svg_scales_down_to_its_card(self):
        rule = re.search(r"\.card svg\[role=img\]\{([^}]*)\}", CSS)
        self.assertIsNotNone(rule, "قاعدة رسوم SVG داخل البطاقة")
        declarations = rule.group(1).replace(" ", "")
        self.assertIn("max-width:100%", declarations)
        self.assertIn("height:auto", declarations)

    def test_long_values_in_definition_lists_wrap_instead_of_widening_the_column(self):
        grid = re.search(r"\.uas-dl\{([^}]*)\}", CSS).group(1).replace(" ", "")
        self.assertIn("grid-template-columns:max-content minmax(0,1fr)".replace(" ", ""), grid)
        value = re.search(r"\.uas-dl dd\{([^}]*)\}", CSS).group(1).replace(" ", "")
        self.assertIn("min-width:0", value)
        self.assertIn("overflow-wrap:anywhere", value)


class StickyTableKeyboardTests(SimpleTestCase):
    """منطقة التمرير العمودي `.uas-tablewrap--sticky` (حد أقصى 70vh) بلا تركيز لا يمرّرها مستخدم لوحة المفاتيح (axe `scrollable-region-focusable`).

    كشفتها المصفوفة في «التقارير الدورية» على الجوال (بطاقات بلا روابط)؛ والعلاج واحد لكل استعمال للصنف.
    """

    def test_every_sticky_table_region_is_keyboard_focusable(self):
        found = 0
        for path in sorted((ROOT / "templates").rglob("*.html")):
            if path.name == "design_gallery.html":
                continue
            for tag in re.findall(r"<section\b[^>]*uas-tablewrap--sticky[^>]*>", path.read_text(encoding="utf-8")):
                found += 1
                with self.subTest(template=str(path.relative_to(ROOT)), tag=tag):
                    self.assertIn('tabindex="0"', tag)
        self.assertEqual(found, 5, "تغيّر عدد استعمالات الصنف؛ حدّث الاختبار عمداً")
