# خطة تنفيذ إصلاحات التدقيق الشامل — الجولة الثانية (harden/clarify/polish)

> خطة مأخوذة من تقرير التدقيق الشامل (الجولة الثانية)، ومعتمدة من المالك بالبنود الأربعة نصًّا.

## البنود المعتمدة

1. **[P1] harden — حاسبة أيام العمل في مهل الرد**
   - دالة مشتركة تحتسب المهلة بأيام العمل فقط وفق `WORKING_WEEKDAYS` (الأحد–الخميس) مع تخطّي `OfficialHoliday`.
   - استخدامها في `apps/findings/views.py` (إرسال الملاحظة + تمديد المهلة) بدل `timedelta(days=...)`.
   - القيمة الافتراضية في `apps/findings/forms.py` تبقى 3 أيام عمل.
   - اختبارات جديدة تشمل عطلًا رسمية ونهايات أسبوع.

2. **[P2] harden — ZIP تدفقي + صفوف استيراد مُخزَّنة + حصانة سجل التدقيق**
   - `engagement_bundle` في `apps/engagements/views.py`: بثّ الأدلة إلى الأرشيف بدون قراءة كاملة في الذاكرة (StreamingHttpResponse أو كتابة مؤقتة ثم FileResponse).
   - `apps/reports/views.py`: تخزين الصفوف المُحلّلة عند الرفع/المعاينة بحيث لا يعيد `import_batch` تحليل الملف في كل زيارة (حقل JSON على `ReportImportBatch` + ترحيل).
   - سجل التدقيق: محفّز append-only موجود مسبقًا على PostgreSQL (لا يُكرَّر)؛ الإجراء المتبقي وفق PRD D4: توثيق سحب صلاحيات UPDATE/DELETE من دور التطبيق عند النشر في `docs/deployment.md` مع أوامر تحقق.

3. **[P2] clarify — تحديث README/PRODUCT + توسيع البحث الشامل**
   - تصحيح عدد الاختبارات (884) في README/PRODUCT وتحديث حالة الوحدات.
   - `global_search` في `apps/core/views.py`: إضافة المهام والخطط والتقارير مع ألقاب قسم عربية مترجمة.

4. **[P3] polish — scope للرؤوس + تسميات حقول برنامج العمل + مرشحات HTMX**
   - `scope="col"`/`scope="row"` لكل `<th>` الناقصة عبر القوالب.
   - تسميات/`aria-label` لحقول برنامج العمل المضمّنة في `templates/engagements/work_program.html`.
   - تحويل مرشحات القوائم المتبقية إلى نمط HTMX (`hx-get`/`hx-target`) على منوال `templates/tasks/my_list.html` بأصغر تغيير صحيح.

## الحماية المطلوبة
- كل نص عربي جديد داخل `{% translate %}` يُضاف إلى `locale/en/LC_MESSAGES/django.po` ثم `python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po`.
- إذا انخفضت مقاييس `tests/test_design_system` تُحدَّث القياسات بـ `UPDATE_DESIGN_BASELINE=1` (تحسّن مقصود فقط).
- لا تغيير على requirements إطلاقًا.

## التحقق
- `python manage.py check` + `makemigrations --check --dry-run`
- `python manage.py test tests` كاملة (DEBUG=1 SECRET_KEY=local-dev-only)
