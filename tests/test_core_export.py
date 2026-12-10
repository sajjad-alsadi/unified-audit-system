import io

import openpyxl

from django.test import SimpleTestCase

from apps.core.export import xlsx_response


class XlsxResponseTests(SimpleTestCase):
    def _load(self, rows):
        response = xlsx_response(sheet_title="اختبار", headers=["العنوان"], rows=rows, filename_prefix="test")
        return openpyxl.load_workbook(io.BytesIO(b"".join(response.streaming_content))).active

    def test_formula_leading_text_stored_as_string(self):
        sheet = self._load([["=1+1"], ["=HYPERLINK(\"http://example.com\")"], ["نص عادي"]])
        self.assertEqual(sheet["A2"].value, "=1+1")
        self.assertNotEqual(sheet["A2"].data_type, "f")
        self.assertEqual(sheet["A3"].value, "=HYPERLINK(\"http://example.com\")")
        self.assertNotEqual(sheet["A3"].data_type, "f")
        self.assertEqual(sheet["A4"].value, "نص عادي")

    def test_none_values_become_empty_cells(self):
        sheet = self._load([[None, 5]])
        self.assertIn(sheet["A2"].value, ("", None))
        self.assertNotEqual(sheet["A2"].data_type, "f")
        self.assertEqual(sheet["B2"].value, 5)
