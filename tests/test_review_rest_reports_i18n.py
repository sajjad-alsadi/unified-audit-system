"""ن-17: تسميات المؤشرات وأعمدة قالب الاستيراد تُترجم عند العرض لا عند استيراد الوحدة."""
from django.test import SimpleTestCase
from django.utils import translation

from apps.reports import importer, labels, views


class LazyLabelTests(SimpleTestCase):
    def test_kpi_labels_follow_active_language(self):
        with translation.override("en"):
            self.assertEqual(str(labels.REGULATORY_LABELS["material_open"]), "Open material findings")
            self.assertNotIn("نسبة", str(labels.PERFORMANCE_LABELS["closure_rate"]))
            self.assertNotIn("الحد", str(labels.REGULATORY_HINTS["regulatory_unprocessed"]))
            self.assertNotIn("إجمالي", str(views.PERIODIC_LABELS["total"]))
        with translation.override("ar"):
            self.assertEqual(str(labels.REGULATORY_LABELS["material_open"]), "الملاحظات الجوهرية المفتوحة")

    def test_import_template_columns_follow_active_language(self):
        with translation.override("en"):
            english = dict(importer.TEMPLATE_COLUMNS)["engagement_number"]
            self.assertNotEqual(str(english), "رقم المهمة")
        with translation.override("ar"):
            self.assertEqual(str(dict(importer.TEMPLATE_COLUMNS)["engagement_number"]), "رقم المهمة")

    def test_header_matching_accepts_arabic_template_under_english_ui(self):
        arabic_labels = []
        with translation.override("ar"):
            arabic_labels = [str(label) for _key, label in importer.TEMPLATE_COLUMNS]
        with translation.override("en"):
            mapping = importer._label_to_key()
            for label in arabic_labels:
                self.assertIn(label, mapping)
