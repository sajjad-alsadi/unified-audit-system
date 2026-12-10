"""مُصدِّر XLSX موحّد لقوائم النظام (نمط followup_export دون تكرار)."""

from io import BytesIO

import openpyxl
from django.http import FileResponse
from django.utils import timezone


def xlsx_response(*, sheet_title, headers, rows, filename_prefix):
    """يبني مصنّفًا بورقة واحدة RTL من رؤوس وصفوف جاهزة (نصوص/أرقام/تواريخ)."""
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = str(sheet_title)
    sheet.sheet_view.rightToLeft = True
    sheet.append([str(header) for header in headers])
    for row in rows:
        sheet.append(["" if value is None else value for value in row])
        for cell in sheet[sheet.max_row]:
            if cell.data_type == "f":
                cell.data_type = "s"
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    filename = f"{filename_prefix}-{timezone.localdate().isoformat()}.xlsx"
    return FileResponse(buffer, as_attachment=True, filename=filename)
