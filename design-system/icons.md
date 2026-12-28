# الأيقونات

Lucide 0.548.0 (ترخيص ISC) من ملف رموز محلي واحد: `templates/components/_icons.html`. شبكة 24، وخط 1.8، ولون النص المجاور.

```django
{% include "components/icon.html" with name="bell" %}
{% include "components/icon.html" with name="chevron-left" flip="1" %}
```

لا تكتب `<use href="#i-…">` يدوياً؛ يحرسه `tests/test_icons.py`. قبل إضافة أيقونة ابحث عن معناها هنا: المعنى الواحد له أيقونة واحدة.

| الأيقونة | الاستعمال |
|---|---|
| `x` | إغلاق النافذة، في الرأس وحده. |
| `layout-dashboard` | لوحة المؤشرات |
| `building-2` | عالم التدقيق |
| `calendar-days` | الخطة السنوية ومنتقي التاريخ |
| `calendar-sync` | الأعمال الدورية |
| `clipboard-check` | مهام التدقيق |
| `list-checks` | مهامي |
| `file-search` | متابعة الملاحظات |
| `search` | البحث |
| `inbox` | ملاحظات جهتي |
| `mail` | سجل البريد |
| `shield-check` | سجل التدقيق |
| `users-round` | المستخدمون |
| `sliders-horizontal` | الإعدادات |
| `globe` | اللغة |
| `bell` | التنبيهات |
| `user-round` | الملف الشخصي |
| `log-out` | خروج (تنعكس في RTL) |
| `chevron-left` | طي الشريط (تنعكس في RTL) |
| `moon` | المظهر الفاتح |
| `monitor` | المظهر التلقائي |
| `sun` | المظهر الداكن |
| `clock` | وقت |
| `ban` | منع |
| `alert-triangle` | مؤشر خطورة |
| `eye` | إظهار كلمة المرور |
| `eye-off` | إخفاء كلمة المرور |
| `calendar-x` | تأخر الإغلاق |
| `lock` | كلمة المرور |
| `crosshair` | تخطيط المخاطر |
| `circle-alert` | خطأ أو معلومة |
| `heart-pulse` | الصحة التشغيلية |
| `trash-2` | طلبات الإتلاف |
| `file-x` | سجل الإتلاف |
| `chevron-down` | طي مجموعة |
| `ellipsis` | المزيد |
| `command` | لوحة الأوامر |
| `archive` | سجل الاحتفاظ |
| `banknote` | السلف والمعاملات |
