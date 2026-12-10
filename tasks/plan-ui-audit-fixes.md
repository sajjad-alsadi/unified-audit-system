# خطة: تدقيق شامل للواجهة وإصلاحات مطلوبة من المالك (2026-12-10)

المصدر: طلب المالك بتدقيق النظام صفحةً صفحة مع إصلاحات محدّدة، وأدلة من لقطات الشاشة.

## الملاحظات التشخيصية

1. **الخطة السنوية لا تظهر لأي دور** (ظهرت للمالك بدور مدير القسم/المعاون): قالب
   `templates/planning/plan_list.html` يفحص `{% if plans %}` بينما العرض يمرّر `page_obj` حصراً،
   فتظهر حالة «لا توجد خطط سنوية بعد.» دائماً حتى مع وجود خطط.
2. **قطع نص القوائم المنسدلة**: Basecoat يرسم سهم `select` على اليمين الفيزيائي مع حشوة نهاية
   منطقية 2rem، و`app.css` (.field select) يفرض `padding:.55rem .8rem` فتلغى الحشوة، وفي RTL
   يتراكب السهم مع النص فيبدو مقطوعاً (نموذج إنشاء مستخدم: الدور/الشعبة/الكيان).
3. **تاريخ العطلة الرسمية** (`apps/settings_i18n/forms.py::OfficialHolidayForm`) حقل نصي يدوي —
   يلزم منتقي تقويم. وكذلك **التاريخ المستهدف في رد المعالجة** (`apps/responses/forms.py::ManagementResponseForm.target_date`).
4. **صفحة الدخول**: روابط مسطّرة (نسيت كلمة المرور/English)، ورقم الإصدار في منتصف اللوحة الجانبية
   بدل الزاوية السفلية اليسرى، ولا يوجد سطر حقوق شركة الساقي برابط موقعها الرسمي.

## التغييرات

| # | الملف | التغيير |
|---|---|---|
| 1 | `templates/planning/plan_list.html` | شرط القائمة على `page_obj.object_list` بدل `plans` غير الممرَّر |
| 2 | `apps/settings_i18n/forms.py` | `widgets = {"date": forms.DateInput(attrs={"type": "date"})}` |
| 3 | `apps/responses/forms.py` | إضافة ودجت `type=date` لحقل `target_date` |
| 4 | `static/css/app.css` | إرجاع حشوة نهاية القوائم المنسدلة (2.25rem) وموضع السهم المنطقي في RTL؛ لفّ نص الخلايا الطويل؛ إزالة تسطير روابط صفحات الدخول؛ تذييل صفحات الدخول (الحقوق + الرابط + الإصدار أسفل يسار) |
| 5 | `templates/base_auth.html` | تذييل موحّد أسفل صفحات ما قبل الدخول: «جميع الحقوق محفوظة لشركة الساقي» رابطاً إلى https://alsaqi.iq + «محدود التداول · vX» في الزاوية السفلية اليسرى؛ إزالة سطر الإصدار من منتصف اللوحة |
| 6 | `templates/base.html` | إضافة سطر الحقوق ورابط الموقع إلى تذييل التطبيق |
| 7 | `templates/accounts/login.html` | توضيح الواجهة: عنوان فرعي يشرح الغاية |
| 8 | `locale/en/LC_MESSAGES/django.po` | إضافة النصوص الجديدة ثم `python scripts/po_tools.py compile` |

## الخروج عن القواعد بمعرفة المالك

- رابط خارجي `https://alsaqi.iq` يخالف قاعدة «لا روابط خارجية» في AGENTS.md §6 (بيئة معزولة)؛
  أُنفّذ بطلب صريح من المالك ويُفتح في لسان جديد بـ`rel="noopener"`. يُرجع للمالك إبقاؤه عند
  النشر المعزول.

## التحقق

- `python manage.py check`
- `python manage.py test tests.test_planning tests.test_settings_i18n tests.test_design_system tests.test_i18n` (أو ما يقابلها) ثم الحزمة كاملة
- `python manage.py makemigrations --check --dry-run`
