# خطة رفع نسبة كمال الواجهة إلى > 90% — المراحل 1–7 (2026/12/07)

معتمدة من المالك: تنفيذ المراحل السبع بالترتيب، كل مرحلة بفرع وDraft PR مستقل، ولوحة المؤشرات حسب الدور ضمن المرحلة 5. كل عمل الواجهة بمهارة ui-ux-pro-max.

## المرحلة 1 — صفحات الأخطاء + وصولية الحقول + autocomplete
- معالجات `handler403/404/500` في `config/urls.py` وقوالب `core/403.html` و`404.html` و`_500.html` (مستقلة بلا سياق).
- وسم `{% field %}`: بناء `aria-describedby` بمعرّفات Django الأصلية (`_helptext`/`_hint`/`_error`)، `role="alert"` لقائمة الخطأ، علامة الإلزام `*`.
- `autocomplete` لنماذج `apps/accounts/forms.py`.

## المرحلة 2 — إكمال طبقة الحقول
- تحويل نماذج التفاصيل المتبقية من `as_p` إلى `{% field %}` (finding_detail ×9، engagement_detail، workpaper_detail، auditee_finding_detail، work_program، plan_detail).
- نمط مدمج `uas-command-form` لنماذج الأوامر داخل الجداول/التفاصيل.

## المرحلة 3 — تعميم بطاقات الجوال
- `uas-cards` + `data-label` على القوائم المتبقية (~20 صفحة).

## المرحلة 4 — توحيد الترويسات والفرز
- `components/page_header.html` بدل h1 الخام (52 قالبًا).
- توسيع `{% sort_header %}` على القوائم المؤهلة.

## المرحلة 5 — لوحة المؤشرات حسب الدور
- `apps/core/views.py::dashboard` يفرّع على `request.user.role.code` (head/supervisor/auditor/viewer/auditee/sysadmin).
- جزئيات `templates/core/dashboard/<role>.html` تعيد استخدام `kpi_card` و`risk_badge`/`status_badge` و`page_header`.
- KPIs حقيقية من Task/Finding/Engagement/Workpaper/AnnualPlan/FollowupRound/Notification/User/AuditEvent، وtone=danger للمتأخر.
- إصلاح خلل l2/h1 في اللوحة الحالية.

## المرحلة 6 — الترجمة
- إكمال msgstr الفارغة في `locale/en/LC_MESSAGES/django.po` (إضافة يدوية بالذيل + `scripts/po_tools.py compile`).

## المرحلة 7 — الطباعة والأداء
- `@media print` في app.css.
- `preload` لملفات Tajawal WOFF2 في `components/_assets.html`.

## القيود الثابتة
- ratchet التصميم (لا hex خارج tokens.css، لا inline styles، العربية عبر translate، extends base)، `check`، `makemigrations --check`، والحزمة الكاملة خضراء قبل كل تسليم.
