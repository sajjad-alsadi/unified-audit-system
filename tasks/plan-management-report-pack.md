# خطة M7-03 — حزمة التقرير الإداري (management-report-pack)

> المرجع: `tasks/plan-m6-m8-roadmap.md` (M7-03) وقرار D-14 في `tasks/decisions-m6-m8.md`.
> الفرع: `vibe/management-report-pack-77f94f` (مبني فوق فرع M7-02 لتوفر `apps/reports/charts.py`).

## النطاق
- PDF موحّد (الملخص التنفيذي، مؤشرات §4.7 مقابل حدود التحمل، الملاحظات الجوهرية، المتأخرات، الخطة السنوية، رسوم M7-02 بلوحة `PDF_PALETTE`).
- حماية وتوزيع عبر `reports.distribution` الحالي (pikepdf) بقيادة `report.distribute`؛ كلمة المرور لا تظهر إلا لمخوّل.
- نسخ صادرة ببصمة SHA-256 وسجل توزيع؛ لا استبدال صامت.

## القرار الحاكم (D-14)
- التوزيع عبر `reports.distribution` الحالي بقيادة `report.distribute`؛ المستلم `head` (قيمة `internal_audit_head`)؛ مستوى السرية «محدود التداول»؛ المحتويات الستة أعلاه.

## التنفيذ
1. `ReportType.MANAGEMENT_PACK` + `RecipientEntity.INTERNAL_AUDIT_HEAD` + ترحيل choices؛ الكتالوج `on_demand/PDF`؛ استثناء النوع من نموذج الإنشاء العام.
2. `apps/reports/labels.py` لتوحيد تسميات المؤشرات بين اللوحة والحزمة.
3. `apps/reports/management_pack.py`: `build_pack_context` (أرقام من `compute_kpis`/`compute_periodic_review_summary` وحقول الملاحظات القائمة) و`render_management_pack_pdf_bytes` و`get_or_create_pack_report` و`generate_management_pack_version` (نسخة append-only ببصمة) و`generate_and_distribute` (معاملة واحدة + حدثا سجل التدقيق).
4. قالب `templates_pdf/reports/management_pack_pdf.html` (A4 أفقي، Noto Naskh Arabic، تذييل «محدود التداول») وشاشة `templates/reports/management_pack.html` بقيادة `report.distribute` + رابط من لوحة المؤشرات.
5. i18n (إضافات فقط) + التجميع، والتوثيق: `docs/specs/reporting.md` §3.4 و`docs/specs/README.md` و`CHANGELOG.md`.

## التحقق
- `DEBUG=1 SECRET_KEY=test python manage.py test tests` كاملة خضراء.
- `makemigrations --check --dry-run` و`check` و`check --deploy` نظيفة؛ حارس التصميم بلا مخالفات جديدة.
- اختبار حماية التنزيل بـ pikepdf (كلمة مرور خاطئة تُرفض، والصحيحة يفتح) واختبار PDF مشروط بتوفر WeasyPrint.
