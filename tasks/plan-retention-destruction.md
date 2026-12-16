# خطة PR 7 — سير عمل الإتلاف (M6-03b) — `retention-destruction-workflow`

## المصدر
- خارطة الطريق: `tasks/plan-m6-m8-roadmap.md` (المهمة 7: `retention-destruction-workflow` — M6-03b، تعتمد على PR 6).
- PRD v0.7 §8.5 (سطر 621): «الجهة الموافقة = مدير القسم عبر مسار اعتماد POL-IS05 بفصل المهام: الطالب ≠ المعتمد ≠ المنفِّذ، مع تسجيل كل إتلاف في سجل دائم يوثق نوع البيانات وتاريخ الإتلاف وطريقته والمسؤول والموافقة».
- PRD v0.7 مصفوفة 9.2 (سطر 665): `retention.approve_destruction` — head فقط ✅ وجميع الأدوار الأخرى ❌.
- PRD D11: الإتلاف يستثني قاعدة «حذف منطقي فقط» بنص صريح، ويُمنع إتلاف أي سجل عليه «حجز رقابي» مع ما يرتبط به (§8.2).
- تنبيه خارطة الطريق: الإتلاف يصطدم بـ `on_delete=PROTECT` فيحتاج مسارًا مخصصًا؛ والنسخ الاحتياطية تحتفظ بالبيانات المتلفة حتى تداولها فيُوثَّق ذلك.

## القرارات المعتمدة (مغلقة — D-18..D-21 بتاريخ 2026-12-16)
- **D-18 — أدوار السير الثلاثي (فصل المهام على مستوى المستخدم) — معتمد:**
  - **الطالب:** حامل `retention.review` (head/supervisor/auditor) — من شاشة سجل الاحتفاظ.
  - **المعتمد:** head عبر صلاحية جديدة `retention.approve_destruction` (حسب مصفوفة 9.2) — **الصلاحية الجديدة الوحيدة (الإجمالي 35)**.
  - **المنفِّذ:** حامل `retention.review` **بلا صلاحية جديدة** (قرار المالك).
  - قيد صارم: المستخدم الثلاثة (طالب/معتمد/منفِّذ) **مختلفون اثنان اثنان** لنفس الطلب؛ يُرفض أي دور مكرر برسالة واضحة.
- **D-19 — وحدة الطلب — معتمد:** الطلب **دفعة كاملة لكل مهمة** (engagement) — لقطة لكل البنود المؤهلة للمهمة وقت الطلب عبر نموذج ابن `DestructionRequestItem`؛ يُمنع طلب نشط ثانٍ لنفس المهمة (قيد جزئي بالقاعدة + فحص بالخدمة).
- **D-20 — الأثر التقني للتنفيذ:** حذف صلب (hard delete) للبنود المدرجة وما يرتبط بها + حذف الملفات الفيزيائية **بعد** إتمام معاملة قاعدة بيانات واحدة؛ أي فشل يتراجع عن المعاملة كاملة ويبقى الطلب في حالته. قبل التنفيذ إعادة تحقق إجبارية لكل بند: الفئة `destruction_allowed=True`، البند ما زال مؤهلًا زمنيًا، بلا حجز رقابي مباشر أو غير مباشر (مهمة فيها `regulatory_hold` فعّال)، والطلب بحالة approved. الحذف عبر queryset بترتيب الأبناء أولًا (EvidenceFile → Workpaper، ResponseAttachment → ManagementResponse → …) لتجاوز `PROTECT` وأساليب `delete()` الملغاة على مستوى الكائن.
  - طريقة الإتلاف الموثقة في السجل: `hard_delete_db_and_media` («حذف صلب من قاعدة البيانات وحذف الملفات»).
- **D-21 — النسخ الاحتياطية — معتمد:** توثيق فقط في `docs/deployment.md` أن النسخ الاحتياطية تحتفظ بالبيانات المتلفة حتى تداولها وفق سياستها (لا تعديل على السكربتات في هذا PR).

## نموذج البيانات (تطبيق apps/retention — امتداد PR 6)
### DestructionRequest (دفعة لكل مهمة)
- `engagement` FK → Engagement (PROTECT) — قيد فريد جزئي: طلب نشط واحد لكل مهمة (status ∈ {requested, approved}).
- `engagement_number` مخزن نصيًا (يبقى بعد حذف المهمة)؛ `requested_by` FK User، `requested_at`، `status` (TextChoices: requested/approved/rejected/executed)، `approver` FK null، `approved_at` null، `rejected_at` null، `rejection_reason` null، `executor` FK null، `executed_at` null، `method` null (يُملأ عند التنفيذ بقيمة `hard_delete_db_and_media`).
### DestructionRequestItem (لقطة بنود الدفعة)
- `request` FK → DestructionRequest (CASCADE)، `category` FK → RetentionCategory (PROTECT)، `kind`، `content_type` FK → ContentType، `object_id` (CharField يدعم UUID/int)، `object_ref` نصي (app.Model#id) يبقى بعد الحذف.
### DestructionRecord (سجل الإتلاف — append-only)
- `request` FK → DestructionRequest (PROTECT)، `item` FK → DestructionRequestItem (PROTECT)، `category_code`، `data_type` (اسم الفئة وقت الإتلاف)، `kind`، `object_ref`، `engagement_number`، `method`، `destroyed_at`، `executor` FK، `approver` FK، `requested_by` FK.
- **محفِّز PostgreSQL** على غرار `audit_event_append_only`: `BEFORE UPDATE OR DELETE ... RAISE EXCEPTION` — يمنع التعديل والحذف على مستوى القاعدة (ترحيل RunPython مع reverse يحذفه؛ اختبارات SQLite تتحقق من حراسة النموذج/الخدمة).

## السير (نقاط النهاية — كلها POST بإعادة توجيه + رسائل)
1. **طلب إتلاف (دفعة):** `POST /retention/requests/create/<engagement_number>/` — صلاحية `retention.review`؛ يعيد التحقق (مهمة مكتملة مؤهلة، بلا حجز مباشر/غير مباشر، فئات مسموحة، بلا طلب نشط للمهمة) ثم ينشئ الطلب بلقطة البنود المؤهلة.
2. **اعتماد:** `POST /retention/requests/<pk>/approve/` — صلاحية `retention.approve_destruction`؛ يمنع اعتماد الطالب لطلبه؛ يمنع الاعتماد إن لم تعد البنود مؤهلة/بلا حجز.
3. **رفض:** `POST /retention/requests/<pk>/reject/` — صلاحية `retention.approve_destruction` مع سبب إجباري؛ الطلب المرفوض يُقفل.
4. **تنفيذ:** `POST /retention/requests/<pk>/execute/` — صلاحية `retention.review`؛ يمنع تنفيذ الطالب لطلبه أو تنفيذ المعتمِد لاعتماده؛ معاملة واحدة: إنشاء سجلات DestructionRecord ثم حذف الصفوف المرتبطة بالبنود (الأبناء أولًا) ثم قفل الطلب executed؛ حذف الملفات الفيزيائية بعد إتمام المعاملة.

### شاشات
- شاشة طلبات الإتلاف `/retention/requests/`: جدول الطلبات (الحالة، المهمة، عدد البنود، الطالب، المعتمد، المنفِّذ) مع أزرار الأدوار حسب الصلاحية؛ `retention.review` يرى الجميع؛ أزرار اعتماد/رفض لـ head؛ زر تنفيذ لحامل retention.review غير الطالب والمعتمد.
- سجل الإتلاف `/retention/records/` (قراءة فقط) — ضمن صلاحية `retention.review`.
- شاشة السجل في 03a تُضاف لها أزرار «طلب إتلاف» لكل مهمة مؤهلة لحاملي retention.review.

## الصلاحيات (seed_roles + المصفوفات)
- صلاحية واحدة جديدة فقط: `retention.approve_destruction` — head فقط (تُضاف إلى PERMISSIONS؛ head يأكلها تلقائيًا لأنها ليست في ADMIN_PERMISSIONS؛ لا تُمنح لأي دور آخر — الإجمالي يصبح 35 صلاحية).
- تحديث: `seed_roles.py`، `tests/test_seeds.py`، `PRD_9_2_MATRIX` في `tests/test_role_matrix.py` (head فقط)، و`EXPECTED_MATRIX` في `tests/test_rbac_and_audit.py` (head يحصل عليها تلقائيًا — لا تغيير إن لم تكن مقيدة).

## الاختبارات (TDD — حمراء أولًا)
- `tests/test_retention_destruction.py` (تقديريًا ~24 اختبارًا):
  - **البذور والمصفوفة:** `retention.approve_destruction` لـ head فقط؛ لا يملكها supervisor/auditor/sysadmin/viewer/auditee.
  - **الطلب (دفعة لكل مهمة):** إنشاء طلب بلقطة بنود المهمة المؤهلة؛ رفض الطلب لمهمة غير مؤهلة/محجوزة مباشرة أو غير مباشرة/بلا بنود مؤهلة/لها طلب نشط مكرر (قيد قاعدة البيانات + الخدمة)؛ صلاحيات نقطة الطلب (review فقط).
  - **الاعتماد:** head يعتمد؛ الطالب لا يعتمد طلبه؛ non-head ممنوع؛ اعتماد دفعة صارت إحدى بنودها محجوزة يُرفض.
  - **الرفض:** سبب إجباري؛ الطلب المرفوض مقفل ولا يُعاد اعتماده.
  - **التنفيذ:** منفّذ حامل review (غير الطالب والمعتمد) ينفذ: تُنشأ سجلات إتلاف لكل بند بكامل الحقول (نوع البيانات/الطريقة/المنفّذ/المعتمد/مرجع الموافقة/التاريخ)؛ الصفوف المرتبطة تُحذف صلبًا (العدّاد قبل/بعد) والملفات تُحذف من MEDIA_ROOT؛ الطالب ≠ المعتمد ≠ المنفِّذ (كل تكرار يُرفض)؛ فشل الحذف يتراجع كليًا (يظل الطلب approved وتُبقى الصفوف)؛ منع تنفيذ غير معتمد أو منفَّذ مسبقًا.
  - **append-only:** محاولة تعديل/حذف DestructionRecord تُفشل عبر حراسة النموذج/الخدمة (المحفِّز على مستوى القاعدة في PostgreSQL).
  - **الواجهة:** شاشة الطلبات/السجل 200 للرؤية الصحيحة و403 لغيرهم؛ أزرار حسب الدور؛ تعريب en/ar.
- حراس الجودة (تصميم/تعريب/قوالب/أيقونات) كما في PR 6.

## التوثيق
- `docs/specs/retention.md`: قسم جديد «سير الإتلاف (M6-03b)» يضم رسم العلاقات، مصفوفة الأدوار الثلاثية، حالات الطلب، حقول السجل، القيود.
- `docs/deployment.md`: بند D-21 (النسخ الاحتياطية والبيانات المتلفة وتداولها).
- `docs/specs/README.md` + `CHANGELOG.md`.

## ترتيب التنفيذ (todo)
1. اعتماد المالك للخطة وإغلاق D-18..D-21.
2. كتابة الاختبارات الحمراء (النموذج/الصلاحيات/السير/الواجهة).
3. النماذج + الترحيلات + المحفِّز.
4. الخدمة (طلبات/اعتماد/رفض/تنفيذ بالمعاملة) + نقاط النهاية + القوالب + nav.
5. seed_roles + المصفوفات الثابتة.
6. التوثيق + الترجمات + حراس الجودة.
7. التحقق الشامل (check + makemigrations + المجموعة الكاملة).
8. Commit + Push + Draft PR + متابعة CI.
