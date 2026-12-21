"""م-44 و م-45 و م-52: قراءة ملف الاستيراد آمنة ومحدودة، والتواريخ متسقة وواعية بالمنطقة، وأحداث السجل لا تحبس قفل السلسلة طوال المعالجة."""
import csv
import io
import zipfile
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from apps.auditlog import service as audit_service
from apps.findings.models import Finding
from apps.reports import importer
from tests import test_reports_import as _source


class ReportImportBase(TestCase):
    """يعيد استخدام تهيئة ReportImportBase دون وراثة اختباراتها."""

    setUp = _source.ReportImportBase.setUp
    _row_by_dict = _source.ReportImportBase._row_by_dict
    _valid_row = _source.ReportImportBase._valid_row


class TrackingUpload(io.BytesIO):
    def __init__(self, content, name):
        super().__init__(content)
        self.name = name
        self.size = len(content)
        self.reads = []

    def read(self, size=-1):
        self.reads.append(size)
        return super().read(size)


def _csv_bytes(rows, header=None):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header or [label for _, label in importer.TEMPLATE_COLUMNS])
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


class ImportFileSafetyTests(ReportImportBase):
    def test_oversized_upload_is_rejected_before_reading_it_whole(self):
        upload = TrackingUpload(b"x" * 64, "big.csv")
        with patch.object(importer, "IMPORT_MAX_FILE_SIZE", 16):
            with self.assertRaises(ValidationError):
                importer.parse_file(upload)
        self.assertNotIn(-1, upload.reads)
        self.assertNotIn(None, upload.reads)

    def test_undecodable_csv_is_a_validation_error_not_a_crash(self):
        upload = SimpleUploadedFile("bad.csv", b"\xff\xfe\x00\x81\x82\x83not-utf8", content_type="text/csv")
        with self.assertRaises(ValidationError):
            importer.parse_file(upload)

    def _xlsx_with_extra_member(self, name, payload):
        out = io.BytesIO()
        importer_template = io.BytesIO()
        import openpyxl

        workbook = openpyxl.Workbook()
        workbook.active.append([label for _, label in importer.TEMPLATE_COLUMNS])
        workbook.save(importer_template)
        with zipfile.ZipFile(io.BytesIO(importer_template.getvalue())) as src, zipfile.ZipFile(
            out, "w", zipfile.ZIP_DEFLATED
        ) as dst:
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == name:
                    data = payload
                dst.writestr(item, data)
            if name not in src.namelist():
                dst.writestr(name, payload)
        return out.getvalue()

    def test_xlsx_decompression_bomb_is_rejected(self):
        content = self._xlsx_with_extra_member("xl/media/padding.bin", b"\0" * (2 * 1024 * 1024))
        upload = SimpleUploadedFile("bomb.xlsx", content)
        with patch.object(importer, "IMPORT_MAX_UNCOMPRESSED_SIZE", 1024 * 1024):
            with self.assertRaises(ValidationError):
                importer.parse_file(upload)

    def test_xlsx_with_dtd_entities_is_rejected(self):
        payload = (
            b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">]>'
            b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">&lol;</workbook>'
        )
        content = self._xlsx_with_extra_member("xl/workbook.xml", payload)
        upload = SimpleUploadedFile("dtd.xlsx", content)
        with self.assertRaises(ValidationError):
            importer.parse_file(upload)

    def test_valid_xlsx_is_read_in_read_only_mode(self):
        import openpyxl

        buffer = io.BytesIO()
        workbook = openpyxl.Workbook()
        workbook.active.append([label for _, label in importer.TEMPLATE_COLUMNS])
        workbook.active.append(self._valid_row())
        workbook.save(buffer)
        calls = []
        real_load = openpyxl.load_workbook

        def spy(*args, **kwargs):
            calls.append(kwargs)
            return real_load(*args, **kwargs)

        with patch("openpyxl.load_workbook", side_effect=spy):
            parsed = importer.parse_file(SimpleUploadedFile("ok.xlsx", buffer.getvalue()))
        self.assertEqual(len(parsed), 1)
        self.assertTrue(calls and calls[0].get("read_only"))


class ImportDateConsistencyTests(ReportImportBase):
    def _parse(self, row):
        return importer.parse_file(SimpleUploadedFile("rows.csv", _csv_bytes([row])))[0]

    def test_closed_date_for_non_closed_status_is_rejected(self):
        row = self._row_by_dict(self._valid_row(), status="in_treatment", closed_at="2025-06-01")
        self.assertTrue(self._parse(row)["errors"])

    def test_closed_before_opened_is_rejected(self):
        row = self._row_by_dict(self._valid_row(), opened_at="2025-06-01", closed_at="2025-02-01")
        self.assertTrue(self._parse(row)["errors"])

    def test_valid_closed_row_passes(self):
        self.assertEqual(self._parse(self._valid_row())["errors"], [])

    def test_imported_dates_use_the_project_timezone_not_the_request_one(self):
        with timezone.override("UTC"):
            value = importer._aware_day(importer._parse_date("2025-02-01"))
        self.assertEqual(value.tzinfo, timezone.get_default_timezone())
        self.assertEqual(timezone.localtime(value, timezone.get_default_timezone()).date().isoformat(), "2025-02-01")


class ImportAuditLockTests(ReportImportBase):
    def test_row_events_are_written_after_all_rows_are_processed(self):
        rows = [self._row_by_dict(self._valid_row(), finding_number=str(n)) for n in range(1, 4)]
        upload = SimpleUploadedFile("rows.csv", _csv_bytes(rows))
        batch, _parsed = importer.preview_batch(upload, self.head)
        counts_at_record = []
        real_record = audit_service.record

        def spy(event_code, **kwargs):
            counts_at_record.append((event_code, Finding.objects.count()))
            return real_record(event_code, **kwargs)

        with patch("apps.reports.importer.record", side_effect=spy):
            created, updated = importer.commit_batch(batch, self.supervisor)
        self.assertEqual((created, updated), (3, 0))
        row_events = [count for code, count in counts_at_record if code == "report_import_finding_created"]
        self.assertEqual(row_events, [3, 3, 3])
