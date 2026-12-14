# خطة — استبدال شرط role.code في engagement_bundle بصلاحيات مسمّاة (M0-01 / البند 0.2)

> المرجع: `tasks/plan-m6-m8-roadmap.md` §M0-01 (P1) و`tasks/todo-m6-m8-roadmap.md` البند 0.2.
> المبدأ: AGENTS §5 — قرار الصلاحية بصلاحيات مسمّاة حصرًا، لا `role.code`.

## المشكلة
- `engagement_bundle` (apps/engagements/views.py:758) يفرض قرار الوصول بفحص `role.code` في `("head", "supervisor", "auditor")` وبتمييز `head` لنطاق الحزمة الكاملة — مخالفة AGENTS §5، وإن كانت اختبارات IDOR الحالية (`tests/test_bundle_idor.py`) خضراء.

## الحل (الحد الأدنى — سلوك مطابق تمامًا)
1. صلاحية جديدة `engagement.export_bundle` (تصدير حزمة ملفات مهمة تدقيق) تُمنح لـ`head` و`supervisor` و`auditor` — تحل محل فحص الانتماء للقائمة، ويصبح المُزيّن `@require_permission("engagement.export_bundle")`.
2. صلاحية جديدة `engagement.bundle_full` (تصدير الحزمة الكاملة) تُمنح لـ`head` حصرًا — تحل محل شرط `role != "head"` لنطاق الأوراق (كامل مقابل المسندة فقط).
3. تحديث `tests/test_role_matrix.py::PRD_9_2_MATRIX` واختبار مصفوفة جديد في `tests/test_seeds.py` ومصفوفة PRD 9.2 (صف تصدير الحزمة).

## ما لا يتغيّر
- سلوك الوصول الظاهري: viewer/sysadmin/auditee ممنوعون، مدقق خارج الفريق ممنوع، الحزمة الكاملة لـ`head` فقط، والمسندة فقط لـ`supervisor`/`auditor` — نفس نتائج `tests/test_bundle_idor.py` بلا تعديل على ملفه.
- باقي مشاهد `role.code` في التطبيق خارج نطاق هذا البند.
- لا تبعيات جديدة، ولا هجرات (أسماء الصلاحيات بيانات تُزرع، ليست حقول نموذج).

## الاختبار أولاً (TDD)
1. أحمر: إضافة الصلاحيتين إلى `PRD_9_2_MATRIX` في `tests/test_role_matrix.py` + اختبار مصفوفة الحزمة في `tests/test_seeds.py` — فشل قبل تعديل `seed_roles.py`.
2. أخضر: تعديل `seed_roles.py` و`engagement_bundle`.
3. `tests/test_bundle_idor.py` كاملة خضراء بلا تعديل + الحزمة الكاملة خضراء.
