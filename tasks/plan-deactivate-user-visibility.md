# خطة: إصلاح اختفاء المستخدم بعد تعطيله من قسم الإدارة

**الحالة:** نُفِّذت بموافقة المالك (فرع `vibe/deactivate-user-visibility-99b304`).
**المهارات:** `debugging-and-error-recovery` (تشخيص) + `test-driven-development` (اختبار يفشل أولًا) + `security-and-hardening` (التغيير يمس `apps/accounts/`).
**المرجعية:** PRD (الإدارة والصلاحيات، الحذف المنطقي) + `AGENTS.md` §5.

## 1. المشكلة والتشخيص (السبب الجذري، لا الأعراض)

- عند «تعطيل» مستخدم من `admin_users` تُنفَّذ `admin_user_deactivate` (`apps/accounts/views.py:506`) فتُضبط قيمتان معًا:
  - `is_active = False` (المقصود: تعطيل)
  - `is_deleted = True` (غير مقصود: حذف منطقي)
- قائمة الإدارة `admin_users` (`apps/accounts/views.py:428`) تُرشّح `is_deleted=False` فقط، فيختفي المستخدم المعطَّل من القائمة نهائيًا.
- لا يوجد أي مسار أو إجراء «تفعيل» في `urls.py` أو `admin_users.html`، فلا سبيل لإرجاعه من الواجهة.
- ملاحظة: تسجيل الدخول كان سيتوقف بمجرد `is_active=False` (انظر `login_view`)؛ ضبط `is_deleted=True` زائد ومخالف لقاعدة «الحذف المنطقي فقط لإجراء الحذف».

**الخلاصة:** التعطيل يُطبِّق حذفًا منطقيًا من غير قصد، ولا يوجد عكس للعملية. هذا سبب «الاختفاء بلا عودة»، وليس خلل عرض.

## 2. الإصلاح (أصغر تغيير صحيح)

| # | الموضع | التغيير |
|---|---|---|
| 1 | `apps/accounts/views.py` — `admin_user_deactivate` | ضبط `is_active=False` فقط (بلا `is_deleted=True`)، مع بقاء إبطال الجلسات وحدث التدقيق `user_deactivated` كما هما. |
| 2 | `apps/accounts/views.py` — جديد `admin_user_activate` | `@require_POST` + `@require_permission("users.manage")`؛ يعيد `is_active=True` لمستخدم غير محذوف منطقيًا، ويسجّل حدث تدقيق `user_activated` داخل نفس `transaction.atomic`. |
| 3 | `apps/accounts/urls.py` | مسار `admin/users/<uuid:user_id>/activate/` باسم `admin_user_activate`. |
| 4 | `templates/accounts/admin_users.html` | زر «تفعيل» (بتأكيد) يظهر للمستخدمين المعطَّلين `not is_active`. |
| 5 | `apps/auditlog/labels.py` | تسمية حدث `user_activated` = «تفعيل مستخدم». |
| 6 | `locale/en/LC_MESSAGES/django.po` | إضافة النصوص الجديدة يدويًا («تفعيل»، «هل تريد تفعيل هذا المستخدم؟»، رسالة النجاح، تسمية الحدث) ثم `python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po`. |

## 3. الاختبارات (حلقة TDD)

ملف: `tests/test_rbac_and_audit.py` (يضم بالفعل اختبارات الإدارة) — قبل أي كود:

1. `test_deactivated_user_stays_in_admin_list`: تعطيل مستخدم عبر `POST admin_user_deactivate` ثم التأكد أن القائمة `admin_users` تعرضه (الاسم في الاستجابة) وأن `is_active=False` و`is_deleted=False`. **يفشل حاليًا** (يثبت الخلل).
2. `test_activate_restores_user_and_records_audit`: بعد التعطيل، `POST admin_user_activate` يعيد `is_active=True` ويسجّل `user_activated` في سجل التدقيق، ولا يعمل على حساب محذوف منطقيًا (404).
3. `test_activate_requires_users_manage_permission`: مستخدم بلا صلاحية `users.manage` يحصل على 403.

## 4. الضوابط الرقابية (لا تُكسر)

- الصلاحيات على الخادم: `users.manage` على مسارَي التعطيل والتفعيل.
- حدث تدقيق لكل إجراء (`user_deactivated` / `user_activated`) عبر `apps.auditlog.service.record` داخل نفس المعاملة.
- لا حذف نهائي؛ `is_deleted` يبقى مخصصًا للحذف المنطقي الفعلي.
- i18n: كل النصوص عبر الترجمة، ومسارا `ar`/`en` لا يتأثران (لا مقارنة مسارات).
- الرسائل لا تكشف وجود/عدم وجود الحساب أكثر مما تقوله الرسائل الحالية.

## 5. التحقق النهائي

- `DEBUG=1 SECRET_KEY=test python manage.py test tests.test_rbac_and_audit`
- ثم الحزمة الكاملة: `python manage.py test tests`
- `python manage.py check` و`makemigrations --check --dry-run` (لا هجرات متوقعة — تغيير منطق عرض/حالة فقط).
- التسليم: فرع `vibe/deactivate-user-visibility-<suffix>` + Draft PR بالعربية.

## 6. ملاحظات للمالك

- سجلات المستخدمين المعطَّلين سابقًا (إن وُجدت) بقيت `is_deleted=True` في قاعدة البيانات؛ لم تعد مشكلة بعد إضافة أمر الاستعادة الآمن (انظر القسم 7).

## 7. إضافة لاحقة بطلب المالك: استعادة السجلات المتأثرة

- **الدليل الرقابي:** فحص الكود أثبت أن زر التعطيل المعيب هو **الكاتب الوحيد** لـ`is_deleted=True` على المستخدمين في كل المستودع، وكل تعطيل سجّل حدث `user_deactivated` (object_type="User"، object_id=id) داخل نفس المعاملة.
- **الأمر:** `python manage.py restore_deactivated_users` (عرض جاف افتراضيًا) و`--apply` للتنفيذ.
- **الشرط الصارم:** `is_deleted=True` **و**`is_active=False` **مع** وجود حدث `user_deactivated` للسجل نفسه — الحذف المنطقي الحقيقي (بلا هذا الدليل) وحساب `is_deleted=True` مع `is_active=True` لا يُمسّان.
- **الرقابة:** كل استعادة داخل `transaction.atomic` مع حدث تدقيق `user_restored` وإشعار أمني لمسؤولي القسم؛ الاختبارات في `tests/test_restore_deactivated_users.py` (6 اختبارات تشمل رفض الحذف الحقيقي ومنع الاستعادة المزدوجة).
