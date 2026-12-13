# خطة — إصلاح تهيئة المدير الأول بدور sysadmin (M0-01 / البند 0.1)

> المرجع: `tasks/plan-m6-m8-roadmap.md` §M0-01 و`tasks/todo-m6-m8-roadmap.md` البند 0.1.
> القرار D-01: اعتمد المالك الخيار المقترح — ينشئ `seed_first_admin` المدير الأول بدور `sysadmin`.
> الأساس: `main` بعد دمج PR #91 (الذي سحب `users.manage` من دور `head`).

## المشكلة
- `seed_first_admin` ينشئ المستخدم الأول بدور `head`.
- PR #91 سحب صلاحيات الإدارة (`users.manage` و`mfa.reset` و`settings.edit`) من `head` إلى `sysadmin`.
- النتيجة: المدير الأول في قاعدة جديدة لا يملك `users.manage` فلا يستطيع إنشاء أي حساب آخر — حالة قفل تهيئة حاجبة.

## الحل المتبّع (الحد الأدنى)
- `apps/accounts/management/commands/seed_first_admin.py`: ربط المستخدم الأول بدور `sysadmin`، وتحديث نص المساعدة ورسالة النجاح.
- `tests/test_seeds.py`: تحديث اختبار البذرة ليؤكد الدور `sysadmin`، وإضافة اختبار يُثبت مسار التهيئة كاملًا: قاعدة جديدة ← `seed_roles` ← `seed_first_admin` ← المدير الأول يملك `users.manage` ويستطيع إنشاء حساب بدور `sysadmin`.
- `docs/deployment.md` و`README.md`: توثيق أن المدير الأول يُنشأ بدور `sysadmin`.
- `tasks/decisions-m6-m8.md`: تسجيل إغلاق D-01 (تُسجَّل بقية القرارات عند بدء مهامها).

## ما لا يتغيّر
- دور `head` يبقى دون صلاحيات الإدارة (نتيجة PR #91 مقصودة).
- شرط «مرة واحدة فقط» وإلزام تغيير كلمة المرور عند أول دخول كما هما.
- لا تبعيات جديدة، ولا هجرات، ولا تغيير على بقية الأدوار.

## الاختبار أولاً (TDD)
1. أحمر: تعديل `test_seed_first_admin_once_only` ليطالب بدور `sysadmin` + اختبار جديد `test_first_admin_can_create_app_admin` — يجب أن يفشل قبل التعديل.
2. أخضر: تعديل `seed_first_admin.py` حتى ينجح.
3. الحزمة الكاملة `python manage.py test tests` خضراء.
