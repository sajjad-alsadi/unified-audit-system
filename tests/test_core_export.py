import io
from unittest import mock

import openpyxl

from django.test import RequestFactory, TestCase

from apps.core.export import xlsx_response


class XlsxResponseTests(TestCase):
    def _request(self):
        request = RequestFactory().get("/")
        request.user = mock.Mock(username="u")
        return request

    def _response(self, rows, **extra):
        with mock.patch("apps.core.export.record") as record:
            response = xlsx_response(
                self._request(), sheet_title="اختبار", headers=["العنوان"], rows=rows,
                filename_prefix="test", audit_event="sample_exported", **extra,
            )
        return response, record

    def _load(self, rows):
        response, _record = self._response(rows)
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

    def test_records_the_audit_event_with_row_count_and_extra_detail(self):
        _response, record = self._response([["a"], ["b"], ["c"]], audit_detail={"tab": "open"})
        record.assert_called_once()
        args, kwargs = record.call_args
        self.assertEqual(args[0], "sample_exported")
        self.assertEqual(kwargs["rows"], 3)
        self.assertEqual(kwargs["tab"], "open")
        self.assertNotIn("a", kwargs.values())  # لا محتوى صفوف في الحدث

    def test_audit_event_is_mandatory_so_no_unaudited_exporter_can_be_added(self):
        with self.assertRaises(TypeError):
            xlsx_response(self._request(), sheet_title="x", headers=["h"], rows=[], filename_prefix="t")

    def test_no_file_when_recording_fails(self):
        with mock.patch("apps.core.export.record", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                xlsx_response(
                    self._request(), sheet_title="x", headers=["h"], rows=[["v"]], filename_prefix="t", audit_event="e"
                )
