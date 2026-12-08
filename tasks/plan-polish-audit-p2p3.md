# خطة تنفيذ ملاحظات التدقيق الشامل (P2/P3) — polish

> الخطة مأخوذة من تقرير التدقيق الشامل واعتمدها المالك باختيار البنود السبعة نصاً.

## البنود المعتمدة

1. **P2-1/P2-4 — توحيد النماذج على طبقة `{% field %}`**
   - accounts: `forgot`، `force_change`، `password_change`، `mfa_setup`، `admin_user_create`، `admin_access_requests` → حلقة `{% for f in form %}{% field f %}{% endfor %}`.
   - صفحات المصادقة ذات التخطيط الخاص (`login`، `login_totp`، `login_recovery`، `reset`) تبقى بتخطيطها (إظهار كلمة المرور/OTP/CapsLock) مع إضافة `role="alert"` لقوائم أخطاء الحقول.
   - reports: `report_form` و`text_list` (نموذج الإنشاء) → توحيد DOM على بنية field.html نفسها (`.field`/`.label`/`uas-required`/`errorlist role=alert`) بالاعتماد على `errors` الموجود في العرض دون تغيير منطق Python.
2. **P2-2 — فلتر `display_name` مركزي** في `apps/core/templatetags/ui.py` (يُرجع `name_en`/`title_en` عند اللغة الإنجليزية مع fallback للعربية) وتعميمه على كل قوالب عرض الحقول ثنائية اللغة (ما عدا القيم المجمّعة والقواميس في kpi_dashboard/import_batch وbase.html الصحيح أصلاً).
3. **P2-3/P3-4 — دلالة جداول التفاصيل**: `scope="row"` لرؤوس الصفوف في جداول مفتاح/قيمة (finding_detail، report_detail، workpaper_detail، response_detail، response_form، profile، entity_detail مع إصلاح بنيتها) + `<thead>` لجدول `_my_results`.
4. **P3-1 — توحيد التواريخ** `|date:"Y/m/d H:i"|bdi` (أو بدون H:i للتواريخ فقط) في 6 مواضع خام + المواعيد النيئة المجاورة لها.
5. **P3-5/P3-6 — uas-cards لجداول الأدلة والمرفقات** + `aria-current="true"` لتبويبات followup_list وnotification_list وأزرار السنة/الربع في kpi_dashboard.
6. **P3-8 — PDF**: متغيّرات CSS مسمّاة بقيم tokens (النص، tint، درجات الخطورة الخمس بنصوصها) مع الإبقاء على `#00CED1` كـ `--uas-pdf-accent` لأن PRD 10.5 يثبّتها لهوية الورق (قرار موثّق في test_design_system) + مسار خطوط مطلق من الإعدادات (`font_dir` عبر `Path.as_uri()`).
7. **P3-2/3/10/11**: `_500.html` بلغة/اتجاه من `{% get_current_language %}` + حالة فراغ لـ `admin_users` + `data-confirm` لتعليم كل الإشعارات مقروءة + healthcheck لخدمة `web` في docker-compose.

## الحراسة المطلوبة
- إضافة القوالب الستة المحوّلة إلى `FIELD_TEMPLATES` في `tests/test_ui_components.py`.
- اختبار جديد لفلتر `display_name` (عربي/إنجليزي/fallback).
- كل نص عربي جديد داخل `{% translate %}` يُضاف إلى `locale/en/LC_MESSAGES/django.po` ثم `python scripts/po_tools.py compile`.
- `UPDATE_DESIGN_BASELINE=1` فقط إذا خفضت القياسات (تحسّن مقصود).

## التحقق
- `python manage.py check` + `makemigrations --check --dry-run`
- `python manage.py test tests` كاملة
- `pip-audit` غير متاح محلياً — لا تغيير على requirements إطلاقاً.
