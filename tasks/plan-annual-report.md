# خطة M6-06 — التقرير السنوي للتدقيق الداخلي (PR 8)

> المرجع: `tasks/plan-m6-m8-roadmap.md` §M6-06 (سطور 123–129)، PRD v0.7 §4.5/§4.21 وسطر 262، `docs/specs/reporting.md` §1 (البنود المؤجلة).
> القرار الوحيد المعلّق الذي يحكم هذه المهمة: **D-08** (مَن يكتب الرأي المهني ومَن يعتمده مع فصل المهام).
> الفرع: `vibe/annual-report-79abad` — PR منفصل — لا دفع إلى main.

## 1. الوضع الراهن (نتائج الدراسة)

- `ReportType` في `apps/reports/models.py` يضم 9 قيم (آخرها `role_exchange`)؛ `CatalogPeriodicity.ANNUAL` موجود جاهزًا في `apps/reports/catalog.py` ولم يُستخدم بعد إلا لتبادل الأدوار.
- دورة حياة التقرير: `draft → under_review → approved → issued → corrected` عبر `STATE_TRANSITIONS` وتحقّق في `PeriodicReport.save()`.
- الصلاحيات القائمة: `report.create` (auditor/head)، `report.review` (supervisor/head)، `report.approve` (head فقط)، `report.issue` (head فقط)، `reports.view_all` (للعرض).
- `report_issue` يولّد النسخة الصادرة عبر `pdf_service.generate_report_version` بـ sha256 وحراس append-only في `ReportVersion` — **آلية اللقطة والتثبيت موجودة** وتصلح أساسًا لتثبيت المؤشرات دون نموذج إضافي.
- `compute_kpis(year, quarter=None, now=None)` في `apps/reports/services.py` يعيد regulatory (4) + performance (5)؛ استدعاؤه بـ `quarter=None` يعطي مؤشرات السنة كاملة — **لا إعادة احتساب متعارضة**.
- `AnnualPlan` في `apps/planning/models.py` بعلامة `status=EFFECTIVE` و`year` فريد — هذه هي «العلاقة المعتمدة» لخطة السنة التالية (لغة، أرقام، مرجع قرار خارجي) دون أي نسخ بيانات.
- `docs/specs/reporting.md` سطر 22: «الرأي المهني المستقل … نص يدوي خارج النظام يُدرج ضمن التقرير السنوي المُدار — أُغلق ضمن §1: يُدار نصًا يدويًا مُدارًا ولا يُولَّد آليًا» — هذه المهمة تنقل الرأي من «خارج النظام» إلى «داخل التقرير المُدار» بحقل/نموذج يدوي.

## 2. نطاق التنفيذ (أربع ركائز)

### 2.1 نوع التقرير الجديد
- إضافة `ANNUAL_INTERNAL_AUDIT = "annual_internal_audit"` إلى `ReportType` بعنوان «التقرير السنوي للتدقيق الداخلي».
- إضافة مدخل الكتالوج في `CATALOG`: دورية `ANNUAL`، مستلم «المدير المفوض»، المصدر «مؤشرات §4.7 + الرأي المهني + خطة السنة التالية»، الصيغة `PDF`.
- تحديث جدول الكتالوج في `docs/specs/reporting.md` وقائمة `report_type` في §مخطط البيانات.
- ترحيل choices تلقائي عبر `makemigrations` (CharField choices — بلا تغيير بيانات).
- لا ربط إلزامي بمهمة (engagement nullable كما هو)؛ `period_quarter` يبقى فارغًا للتقرير السنوي.

### 2.2 المؤشرات بلقطة داخل النسخة الصادرة
- في `build_report_context`/`pdf.py`: عند النوع `annual_internal_audit` تُستدعى `compute_kpis(year=report.period_year, quarter=None)` وتُعرض في قسم «مؤشرات المتابعة §4.7» داخل الـ PDF.
- **اللقطة = النسخة الصادرة نفسها:** الـ PDF يُولَّد لحظة `report_issue` ويُثبَّت في `ReportVersion` بـ sha256 وحراس عدم تعديل قائمين (تعديل sha256/الملف/الحقول يرمي `ValidationError`) — المؤشرات داخل النسخة لا تتغير حتى مع تغيّر البيانات لاحقًا، وأي تصحيح = نسخة جديدة مرقّمة (`report_correct`). لا حقول جديدة ولا JSON snapshot — الأصل الموقّع هو الحكم.
- عرض المؤشرات ذاته (القيم/الأهداف/الالتزام) بإعادة الاستخدام دون تعديل دوال الاحتساب.

### 2.3 الرأي المهني المستقل (يدوي) — ويُغلق به D-08
- نموذج جديد `AnnualAuditOpinion` في `apps/reports/models.py`: `OneToOne` مع `PeriodicReport` (PROTECT)، `body = TextField`، `prepared_by` (FK PROTECT)، `approved_by` (FK PROTECT nullable)، `approved_at` (nullable)، `created_at/updated_at`.
- لا توليد آلي إطلاقًا: النص يدخل يدويًا عبر نموذج مستقل في صفحة تفاصيل التقرير (قسم يظهر للنوع السنوي فقط).
- «رأي مكتمل» = نص غير فارغ + `approved_by` + `approved_at` (أي رأي مُعتمَد).
- **قيد الحالة (مطلوب في الخارطة):** في `PeriodicReport.save()` عند النوع `annual_internal_audit` والانتقال إلى `approved`: يجب وجود رأي مكتمل وإلا `ValidationError` — اختبار أحمر أولًا.
- **فصل المهام:** تحقق في الخدمة عند الحفظ/الاعتماد: `approved_by ≠ prepared_by` (وقيد على مستوى النموذج).
- تعديل الرأي قبل الاعتماد مسموح؛ بعد الاعتماد يُجمَّد النص (append-only للنسخة المعتمدة: أي تعديل = رفض، والتقرير يعود draft إن لزم عبر `report_return_draft`).
- الصلاحيات (تُغلق مع D-08 — انظر §3): صلاحيتان جديدتان في `seed_roles.py` + `tests/test_seeds.py` + مصفوفة PRD 9.2، وعرض الرأي ضمن `reports.view_all` دون صلاحية عرض جديدة.

### 2.4 خطة السنة التالية (ربط لا نسخ)
- في صفحة التفاصيل وفي الـ PDF: قسم «خطة تدقيق السنة التالية» يعرض **العلاقة المعتمدة فقط**: `AnnualPlan.objects.filter(year=period_year+1, status=EFFECTIVE, is_deleted=False).first()` — العنوان (ar/en) وسلّم الحالة ومرجع قرار الإدارة العليا وتاريخه.
- إن لم توجد خطة معتمدة: يعرض «غير مرتبطة بعد» (label) — **غير مانع** للإصدار (اعتماد الخطة سابق للسنة عادة ويُتابع إدارتيًا؛ لا يضيف النظام قيدًا خارج نطاق الخارطة). لا نسخ أي بيانات بنود.

## 3. القرار D-08 المقترح (يُعرض على المالك قبل أي تنفيذ)

- **السياق:** الخارطة تشترط حسم «مَن يكتب الرأي ومَن يعتمده» مع فصل المهام قبل التنفيذ. القيد البنيوي: من يعتمد الرأي يجب أن يكون مختلفًا عن من كتبه، ومن يعتمد التقرير مسبقًا هو head (`report.approve`).
- **الخيار (أ) — المقترح:** صلاحيتان جديدتان: `report.opinion_write` لكتابة/تعديل مسودة الرأي (تُمنح لـ **supervisor** وhead)، و`report.opinion_approve` لاعتماد الرأي (تُمنح لـ **head** فقط). فصل المهام بقاعدة صريحة: `approved_by ≠ prepared_by` — عمليًا يكتب مسودة الرأي مسؤول الشعبة (أو head) ويعتمدها رئيس القسم قبل اعتماد التقرير. الاتساق: نفس سلّم العمل (auditor/supervisor → head) المتبع في workpapers والتقارير، وتُرفع الأدوات الإجمالية من 35 إلى **37**.
- **الخيار (ب):** بلا صلاحيات جديدة: الكتابة لمن يملك `report.create` (auditor/head) والاعتماد لمن يملك `report.approve` (head)، مع نفس قيد `approved_by ≠ prepared_by` (عمليًا: يجب أن يكتبها auditor لأن head يعتمد). أبسط للمصفوفة لكن يخلط تدبير الرأي السنوي بتدبير التقارير الدورية العامة.
- **الخيار (ج):** مُعِدّ = head فقط عبر `report.opinion_write`، ومعتمد = لا اعتماد داخلي (المجال الخارجي) — يتعارض مع شرط «مُعِدّ، معتمد، وقت» الثلاثي في الخارطة، لذا لا يُوصى به.

**الخيار المعروض لاعتماد المالك: (أ)** — وإلا يُنفَّذ ما يعتمده حرفيًا.

## 4. الاختبارات (TDD — حمراء قبل التنفيذ)

ملف جديد `tests/test_annual_report.py` (بنمط `tests.base` + `client.logout()` أولًا في `_login`):
1. إنشاء تقرير `annual_internal_audit` يظهر في قائمة التقارير وتفاصيله 200 (ar/en).
2. الكتالوج: مدخل السنوي بدورية annual والمستلم المدير المفوض (اختبار CATALOG).
3. قيد الحالة: تقرير سنوي under_review بلا رأي → محاولة اعتماد = فشل (ValidationError/رسالة) وتبقى under_review.
4. الرأي: كتابة بواسطة حامل `report.opinion_write` (supervisor) → 200/يعمل؛ موظف بلا الصلاحية → 403.
5. فصل المهام: اعتماد الرأي من كاتبه نفسه → مرفوض؛ اعتماد من head (مختلف) → رأي مكتمل.
6. بعد اكتمال الرأي: اعتماد التقرير under_review → approved ينجح.
7. الصلاحيات الجديدة في المصفوفة: `report.opinion_write` (supervisor/head)، `report.opinion_approve` (head فقط) — عبر `tests/test_seeds.py`.
8. المؤشرات: سياق PDF للتقرير السنوي يتضمن مفاتيح compute_kpis (regulatory/performance) للسنة كاملة (quarter=None).
9. خطة السنة التالية: تقرير سنة Y مع AnnualPlan فعّالة لسنة Y+1 → يظهر رابطها/عنوانها؛ بلا خطة → «غير مرتبطة» بلا انهيار.
10. رسالة/قسم الرأي لا يظهران للنوع غير السنوي (عزل النوع).

## 5. التوثيق والترجمات وحراس الجودة

- `docs/specs/reporting.md`: صف الكتالوج السنوي + قسم «التقرير السنوي والرأي المهني» (سير الرأي، قيد الحالة، فصل المهام، اللقطة في النسخة الصادرة، ربط خطة Y+1) + إزالة/تحديث بند «خارج النظام» (سطر 22) وسطر ملاحظة §1.
- `docs/PRD-unified-audit-system-v0.7.md` §9.2: صفّا الصلاحيتين الجديدتين.
- `docs/specs/README.md` (سجل المواصفات) + `CHANGELOG.md`.
- `locale/en/LC_MESSAGES/django.po`: كل msgid الجديدة + `python3 scripts/po_tools.py compile`.
- حراس الجودة: فئات CSS معرفة فقط، `<caption class="sr-only">` + `th scope="col"` + `data-label`، لا skip/noqa جديدة.
- التحقق: `manage.py check` + `makemigrations --check` + المجموعة الكاملة عبر nohup (الأساس بعد PR 7: 1475 اختبارًا، skipped=13).

## 6. ملفات متوقعة التغيير

`apps/reports/models.py` (+AnnualAuditOpinion +النوع الجديد +قيد الحالة)، `apps/reports/catalog.py`، `apps/reports/services.py` (خدمة حفظ/اعتماد الرأي)، `apps/reports/views.py` (عرض/كتابة/اعتماد الرأي)، `apps/reports/urls.py`، `apps/reports/pdf.py` (سياق السنوي)، `apps/reports/migrations/00xx_*`، `templates/reports/report_detail.html` (قسم الرأي + خطة Y+1) وربما `opinion_form.html`، `apps/accounts/management/commands/seed_roles.py`، `tests/test_annual_report.py`، `tests/test_seeds.py`، `tests/test_role_matrix.py` إن لزم، التوثيق أعلاه، django.po.
