"""مُصدِّر XLSX موحّد لقوائم النظام: نقطة العبور الوحيدة لتصدير القوائم، ويسجّل حدث تدقيق لكل تصدير (S3)."""

from io import BytesIO

import openpyxl
from django.db import transaction
from django.http import FileResponse
from django.utils import timezone

from apps.accounts.middleware import client_ip
from apps.auditlog.service import record


def xlsx_response(request, *, sheet_title, headers, rows, filename_prefix, audit_event, audit_detail=None):
    """يبني مصنّفًا بورقة واحدة RTL من رؤوس وصفوف جاهزة (نصوص/أرقام/تواريخ) ويسجّل `audit_event` قبل إرجاع الملف.

    الحدث إلزامي (لا مُصدِّر بلا تدقيق) ويُسجَّل بعد بناء المصنّف وقبل الاستجابة داخل معاملة؛ فشل التسجيل يرفع
    الاستثناء فلا يخرج ملف (AGENTS §5: الفشل المغلق). التفاصيل: عدد الصفوف وسياق التصفية، دون محتوى الملف.
    """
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
    with transaction.atomic():
        record(
            audit_event,
            actor=request.user,
            ip=client_ip(request),
            object_type="Export",
            rows=sheet.max_row - 1,
            **(audit_detail or {}),
        )
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    filename = f"{filename_prefix}-{timezone.localdate().isoformat()}.xlsx"
    return FileResponse(buffer, as_attachment=True, filename=filename)
