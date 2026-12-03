# قائمة مهام التنفيذ: إصلاح نتائج مراجعة جودة M0

> المرجع التفصيلي: `tasks/plan.md`. لا يبدأ التنفيذ قبل موافقة المالك.

## المرحلة 1: الإصلاحات الحرجة والمطلوبة

### المهمة 1: إصلاح محقّق نطاق البريد وتحويل اختباره إلى اختبار حقيقي
**الملفات:** `apps/accounts/models.py`، `tests/test_rbac_and_audit.py`
- [x] استبدال `email_domain_validator` بمطابقة موجبة مهربة النقطة: `RegexValidator(rf"^[^@]+@{re.escape(EMAIL_DOMAIN)}$")` دون `inverse_match`
- [x] إعادة كتابة `test_email_domain_enforced` بحيث يتحقق من مفتاح الخطأ `'email'` تحديداً
- [x] حالة سالبة: `bad@gmail.com` تُرفض، و`user@alsaqi.iq.evil.com` تُرفض
- [x] حالة موجبة: `user@alsaqi.iq` يمرّ
- [x] اختبار مركّز ناجح: `DEBUG=1 SECRET_KEY=test /tmp/uas-venv/bin/python manage.py test tests.test_rbac_and_audit`
- [x] تحقق طفرة: قلب الإصلاح مؤقتاً → الاختبار يفشل

### المهمة 2: قراءة عنوان IP العميل خلف وكيل موثوق
**الملفات:** `apps/accounts/middleware.py`، `config/settings.py`، `docker-compose.yml`، `tests/test_sessions_and_middleware.py`
- [x] إضافة `TRUSTED_PROXIES` إلى الإعدادات (متغير بيئة، فارغ افتراضياً)
- [x] تعديل `client_ip()`: قراءة `X-Real-IP` فقط إذا كان `REMOTE_ADDR` ضمن `TRUSTED_PROXIES`، وإلا `REMOTE_ADDR`
- [x] ضبط `TRUSTED_PROXIES` في `docker-compose.yml` لبيئة الإنتاج (شبكة الحاويات الداخلية)
- [x] اختبار جديد يغطي الحالات الثلاث: بلا قائمة / وكيل موثوق / وكيل غير موثوق (تُهمل الترويسة)
- [x] الحزمة الكاملة ناجحة و`manage.py check` نظيف

## نقطة التحقق: بعد المهمتين 1-2
- [x] الحزمة الكاملة 44+ اختباراً ناجحة
- [x] `manage.py check` نظيف
- [x] فحص يدوي: بريد `@alsaqi.iq` يمرّ و`gmail.com` يُرفض بمفتاح خطأ `'email'`
- [x] مراجعة المالك قبل فتح طلب الدمج

## المرحلة 2 (اختيارية — بحسب قرار المالك في الأسئلة المفتوحة)

### المهمة 3: تنظيفات Nit من المراجعة
**الملفات:** `apps/accounts/models.py`، `apps/accounts/views.py`
- [x] دمج غلاف `check_password_against` في موضع استدعائه الوحيد
- [x] رفع استيرادات `admin_roles` إلى رأس الملف
- [x] الحزمة الكاملة ناجحة دون تغيير سلوك

## نقطة الإكمال
- [x] كل معايير القبول مستوفاة
- [x] `CHANGELOG.md` محدّث بمدخل الإصلاحات (تحت `[غير منشور]`، قسم `#### أُصلح`)
- [x] commit بالعربية + دفع + فتح طلب دمج (غير مسودة) بقالب المستودع — جاهز لمراجعة المالك ودمجه يدوياً
