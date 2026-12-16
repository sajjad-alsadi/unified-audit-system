# خطة PR 7 — سير عمل الإتلاف (M6-03b) — `retention-destruction-workflow`

## المصدر
- خارطة الطريق: `tasks/plan-m6-m8-roadmap.md` (المهمة 7: `retention-destruction-workflow` — M6-03b، تعتمد على PR 6).
- PRD v0.7 §8.5 (سطر 621): «الجهة الموافقة = مدير القسم عبر مسار اعتماد POL-IS05 بفصل المهام: الطالب ≠ المعتمد ≠ المنفِّذ، مع تسجيل كل إتلاف في سجل دائم يوثق نوع البيانات وتاريخ الإتلاف وطريقته والمسؤول والموافقة».
- PRD v0.7 مصفوفة 9.2 (سطر 665): `retention.approve_destruction` — head فقط ✅ وجميع الأدوار الأخرى ❌.
- PRD D11: الإتلاف يستثني قاعدة «حذف منطقي فقط» بنص صريح، ويُمنع إتلاف أي سجل عليه «حجز رقابي» مع ما يرتبط به (§8.2).
- تنبيه خارطة الطريق: الإتلاف يصطدم بـ `on_delete=PROTECT` فيحتاج مسارًا مخصصًا؛ والنسخ الاحتياطية تحتفظ بالبيانات المتلفة حتى تداولها فيُوثَّق ذلك.

## القرارات المقترحة (بانتظار اعتماد المالك — D-18..D-21)
- **D-18 — أدوار السير الثلاثي (فصل المهام على مستوى المستخدم):**
  - **الطالب:** حاملو `retention.review` (head/supervisor/auditor) — من شاشة سجل الاحتفاظ.
  - **المعتمد:** head عبر صلاحية جديدة `retention.approve_destruction` (حسب مصفوفة 9.2).
  - **المنفِّذ:** sysadmin عبر صلاحية جديدة `retention.execute_destruction` (sysadmin فقط) — دور تقني ينفذ الحذف دون اطلاع على المحتوى (§9.5).
  - قيد صارم: المستخدم الثلاثة (طالب/معتمد/منفِّذ) **مختلفون اثنان اثنان** لنفس الطلب؛ يُرفض أي دور مكرر برسالة واضحة.
- **D-19 — وحدة الطلب:** طلب واحد لكل بند مرشح (مرجع content_type + object_id) — مطابق لحبيبية سجل 03a؛ يُمنع طلب مكرر لبند له طلب نشط (requested/approved) عبر قيد جزئي في القاعدة + فحص في الخدمة.
- **D-20 — الأثر التقني للتنفيذ:** حذف صلب (hard delete) للصف المستهدف وما يرتبط به ضمن **معاملة قاعدة بيانات واحدة** تشمل حذف الملفات الفيزيائية للأدلة/المرفقات؛ أي فشل يتراجع عن المعاملة كاملة ويبقى الطلب في حالته. قبل التنفيذ إعادة تحقق إجبارية: الفئة `destruction_allowed=True`، البند ما زال مؤهلًا زمنيًا، بلا حجز رقابي مباشر أو غير مباشر (مهمة فيها `regulatory_hold` فعّال)، والطلب بحالة approved.
  - طريقة الإتلاف الموثقة في السجل: `hard_delete_db_and_media` («حذف صلب من قاعدة البيانات وحذف الملفات»).
- **D-21 — النسخ الاحتياطية:** توثيق فقط في `docs/deployment.md` أن النسخ الاحتياطية تحتفظ بالبيانات المتلفة حتى تداولها وفق سياستها (لا تعديل على السكربتات في هذا PR).

## نموذج البيانات (تطبيق apps/retention — امتداد PR 6)
### DestructionRequest
- `category` FK → RetentionCategory (PROTECT)، `content_type` FK → ContentType، `object_id` (CharField/UUID حسب الهدف)، فهرس فريد جزئي على (content_type, object_id) بشرط status ∈ {requested, approved}.
- `engagement` FK → Engagement (PROTECT, null=True) لتوثيق السياق؛ `engagement_number` مخزن نصيًا (يبقى بعد حذف المهمة).
- `kind` (نص معرَّف: ملاحظة/توصية/... كما في 03a)، `requested_by` FK User، `requested_at`، `status` (TextChoices: requested/approved/rejected/executed)، `approver` FK null، `approved_at` null، `rejected_at` null، `rejection_reason` null، `executor` FK null، `executed_at` null، `method` null (يُملأ عند التنفيذ).
- بذرة حالات الطلب تُقفل عند التنفيذ: الطلب المنفَّذ لا يُعدَّل (نفس محفِّز الحماية على السجل، مع حراسة save في النموذج).

### DestructionRecord (سجل الإتلاف — append-only)
- `request` FK one-to-one → DestructionRequest (PROTECT)، `category_code`، `data_type` (اسم الفئة وقت الإتلاف)، `kind`، `object_ref` (نص: app.Model#id)، `engagement_number`، `method`، `destroyed_at`، `executor` FK، `approver` FK، `requested_by` FK.
- **محفِّز PostgreSQL** على غرار `audit_event_append_only`: `BEFORE UPDATE OR DELETE ... RAISE EXCEPTION` — يمنع التعديل والحذف على مستوى القاعدة (ترحيل RunPython مع reverse يحذفه؛ اختبارات SQLite تتخطى المحفِّز وتتحقق من حراسة النموذج/الخدمة).

## السير (نقاط النهاية — كلها POST بإعادة توجيه + رسائل)
1. **طلب إتلاف:** `POST /retention/register/<category>/<kind>/<object_id>/request/` — صلاحية `retention.review`؛ يعيد التحقق الكامل (مؤهل، بلا حجز، الفئة مسموحة، بلا طلب نشط) ثم ينشئ طلبًا.
2. **اعتماد:** `POST /retention/requests/<pk>/approve/` — صلاحية `retention.approve_destruction`؛ يمنع اعتماد الطالب لطلبه؛ يمنع الاعتماد إن لم يعد البند مؤهلًا/بلا حجز.
3. **رفض:** `POST /retention/requests/<pk>/reject/` — صلاحية `retention.approve_destruction` مع سبب إجباري؛ الطلب المرفوض يُقفل.
4. **تنفيذ:** `POST /retention/requests/<pk>/execute/` — صلاحية `retention.execute_destruction`؛ يمنع تنفيذ المنفِّذ لطلبه أو لاعتماده؛ معاملة واحدة: إنشاء DestructionRecord ثم حذف الصف/الصفوف المرتبطة والملفات ثم قفل الطلب executed.

### شاشات
- شاشة طلبات الإتلاف `/retention/requests/`: جدول الطلبات (الحالة، البند، الطالب، المعتمد، المنفِّذ) مع أزرار الأدوار حسب الصلاحية؛ `retention.review` يرى الجميع؛ أزرار اعتماد/رفض لـ head؛ زر تنفيذ لـ sysadmin.
- سجل الإتلاف `/retention/records/` (قراءة فقط) — ضمن صلاحية `retention.review`.
- شاشة السجل في 03a تُضاف لها أزرار «طلب إتلاف» لكل مرشح لحاملي retention.review.

## الصلاحيات (seed_roles + المصفوفات)
- `retention.approve_destruction` — head فقط (يُضاف إلى ADMIN_PERMISSIONS كي لا يسرَ لـ head تلقائيًا… **تنبيه:** head يأكل كل شيء عدا ADMIN_PERMISSIONS؛ هنا المطلوب head فقط، لذا تُضاف إلى PERMISSIONS وتُمنح لـ head في MATRIX صراحة، ولا تُمنح لغيره؛ بما أن head يأكلها تلقائيًا ولا يحملها غيره افتراضيًا، لا حاجة لإدخالها في ADMIN_PERMISSIONS — تُترك خارج ADMIN_PERMISSIONS وتُمنح عبر «الأكل» التلقائي لـ head مع صفر منح يدوية لأدوار أخرى).
- `retention.execute_destruction` — sysadmin فقط: تُضاف إلى MATRIX["sysadmin"] وتُدرج في ADMIN_PERMISSIONS لمنع تسرُّبها إلى head.
- تحديث: `seed_roles.py`، `tests/test_seeds.py`، `PRD_9_2_MATRIX` في `tests/test_role_matrix.py`، `EXPECTED_MATRIX` في `tests/test_rbac_and_audit.py` (المجموع يصبح 36 صلاحية).

## الاختبارات (TDD — حمراء أولًا)
- `tests/test_retention_destruction.py` (تقديريًا ~24 اختبارًا):
  - **البذور والمصفوفة:** وجود الصلاحيتين الجديدتين وتوزيعهما (head/approve، sysadmin/execute فقط).
  - **الطلب:** إنشاء طلب من مرشح مؤهل؛ رفض الطلب لبند غير مؤهل/محجوز مباشرة أو غير مباشرة/فئة بلا إتلاف/طلب نشط مكرر (قيد قاعدة البيانات + الخدمة)؛ صلاحيات نقطة الطلب (review فقط).
  - **الاعتماد:** head يعتمد؛ الطالب لا يعتمد طلبه (403/رفض)؛ non-head ممنوع؛ اعتماد بند صار محجوزًا يُرفض.
  - **الرفض:** سبب إجباري؛ الطلب المرفوض مقفل ولا يُعاد اعتماده.
  - **التنفيذ:** منفّذ sysadmin ينفذ: يُنشأ سجل إتلاف بكامل الحقول (نوع البيانات/الطريقة/المنفّذ/المعتمد/مرجع الموافقة/التاريخ)؛ الصفوف المرتبطة تُحذف صلبًا (العدّاد قبل/بعد) والملفات تُحذف من MEDIA_ROOT؛ الطالب ≠ المعتمد ≠ المنفِّذ (كل تكرار يُرفض)؛ فشل الحذف يتراجع كليًا (يظل الطلب approved ويبقى الصف)؛ منع تنفيذ غير معتمد أو منفَّذ مسبقًا.
  - **append-only:** محاولة تعديل/حذف DestructionRecord عبر queryset تُفشل (حراسة النموذج؛ اختبار المحفِّز معلَّم بـ skipUnless postgres إن وُجد مزود postgres في الاختبارات — دون إضافة skip جديدة إن منعتها القواعد، سنستخدم فحص vendor داخل الاختبار بدل skip).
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
