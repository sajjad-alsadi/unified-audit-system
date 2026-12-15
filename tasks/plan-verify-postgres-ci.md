# خطة البند 0.6: التحقق من تشغيل `tests-postgres` في CI (M0-01)

## السياق

بند 0.6 من الخطة المعتمدة: «تشغيل `tests-postgres` في CI والتحقق من تنفيذ الاختبارات التي
تُتخطى محلياً بلا `POSTGRES_*`». وظيفة `tests-postgres` موجودة بالفعل في
`.github/workflows/tests.yml` (خدمة `postgres:16-alpine` مثبّتة الdigest مع متغيرات
`UAS_TEST_POSTGRES_*`) وتُنفَّذ في كل PR — المطلوب إذن هو **التحقق الموثَّق** من أن اختبارات
التكامل التي تتطلب PostgreSQL حقيقياً تُنفَّذ فعلاً هناك ولا تُتخطى.

## منهجية التحقق

مقارنة سجلات وظيفتَي `tests` و`tests-postgres` في نفس التشغيل على main
(تشغيل دمج PR #98 — `49457406350`، بتاريخ 2026-12-15):

- وظيفة `tests` (sqlite محلي): اختبارات الصنف `PostgresAppRoleIntegrationTests` في
  `tests/test_db_privileges.py` تظهر `... skipped` بسبب «يتطلب PostgreSQL حقيقياً».
- وظيفة `tests-postgres`: نفس الاختبارات تظهر `... ok`، والمجموع `Ran 1362 tests ... OK`
  بلا أي تخطٍّ لصنف التكامل.

## النتيجة

- **ملاحظة تصحيحية**: القائمة ذكرت 3 اختبارات، والعدد الفعلي لاختبارات التكامل في
  `PostgresAppRoleIntegrationTests` هو **4**:
  1. `test_app_role_can_insert_but_not_update_or_delete`
  2. `test_deploy_check_clean_for_limited_app_role`
  3. `test_deploy_check_flags_superuser_runtime_account`
  4. `test_append_only_trigger_blocks_even_the_owner`
- الأربعة كلها تُتخطى في `tests` وتُنفَّذ بنجاح في `tests-postgres`.
- **لا تغيير في الشيفرة أو الworkflow مطلوب** — هذا PR توثيقي فقط (أدلة التحقق في
  `tasks/todo-verify-postgres-ci.md` و`CHANGELOG.md`).

## التحقق

- `gh run view --job <tests-postgres>` على تشغيل main الأخير: الأربعة `ok` + `Ran 1362 tests — OK`.
- `gh run view --job <tests>` على نفس التشغيل: الأربعة `skipped` (sqlite، السلوك المتوقع).
- محلياً بلا `UAS_TEST_POSTGRES_HOST`: التخطي نفسه (skipped=13 في آخر حزمة كاملة).
