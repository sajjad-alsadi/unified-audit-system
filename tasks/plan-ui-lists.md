# خطة الدفعة الرابعة: ترقيم القوائم، شارات الحالة، فرز الأعمدة، وروابط العودة

الفرع: `vibe/ui-lists-08ab71` (من main عند cb9f16b بعد دمج PR #40).

## المجموعة 1: ترقيم صفحات القوائم غير المرقّمة
- مُساعد مشترك `apps/core/pagination.py`: `paginate(request, items)` → (page_obj, querystring بدون page)، حجم الصفحة 25.
- Views: `engagement_list`، `plan_list`، `report_list`، `text_list`، `followup_list` (rows Pythonية).
- القوالب: تحويل الحلقة إلى `page_obj` + تضمين `components/pager.html` مع `querystring`.
- **استثناء**: `entity_list` يعرض شجرة (`_tree_rows`) — الترقيم/الفرز يكسر التسلسل الهرمي، يبقى بلا ترقيم (موثّق).

## المجموعة 2: شارات الحالة المتبقية (وسم status_badge موجود منذ الدفعة الأولى)
- توسيع `STATUS_VARIANTS` في `ui.py`: حالات المهام (assigned/blocked/done)، المهمة التدقيقية (planned/in_progress/under_review/reporting/completed/cancelled)، التقرير (under_review/issued/corrected)، الاستيراد (previewed/committed/rejected)، جولات المتابعة (partially_done/not_done).
- القوالب: `engagement_list`، `tasks/_my_results.html`، `import_dashboard`، `import_batch`، `engagement_detail` (×3)، `plan_detail`، `work_program`، `finding_detail` (جولة المتابعة).

## المجموعة 3: فرز أعمدة من الخادم
- وسم `{% sort_header field label %}` في `ui.py` (يقرأ request من السياق): يرسم `<th scope="col" aria-sort>` برابط يحافظ على بقية معاملات الاستعلام ويبدّل الاتجاه.
- `log_list`: قائمة بيضاء (created_at افتراضيًا تنازليًا، event_code، username_snapshot، object_type، result) — فرز DB.
- `followup_list`: فرز Python بقائمة بيضاء (due_date افتراضيًا، status، entity، number) مع tab/entity محفوظة في الرابط.
- CSS: تنسيق روابط رؤوس الأعمدة.

## المجموعة 4 (مكسب سريع): روابط العودة
- `engagement_detail` و`plan_detail`: رابط عودة أعلى الصفحة إلى القائمة.

## التوثيق والاختبارات
- `docs/design-system.md` §3: صفوف ترقيم/فرز/شارات الحالة. `CHANGELOG.md` مدخل جديد.
- مدخلات ترجمة جديدة لروابط العودة + ترجيع `.mo`.
- اختبارات: صنف `ListsAndSortingTest` في `tests/test_ui_components.py` (وسم sort_header، المُساعد، تضمينات pager، شارات الحالة، روابط العودة، CSS).
- الحزمة الكاملة + check + makemigrations --check.

## خارج النطاق (موثّق)
- ترقيم/فرز `entity_list` (شجرة)؛ فرز بقية القوائم (عناصر قليلة أو مرتبة افتراضيًا)؛ ترقيم `my_tasks` (عليه HTMX ولوحة كانبان — يحتاج تصميمًا مستقلًا)؛ ألوان خطر الـ KPI (فجوة 4).
