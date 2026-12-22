نافذة قراءة بلا نموذج: حدث تدقيق، أو سجل تغييرات، أو كلمة مرور توزيع.

```html
<a href="/audit-log/…/" class="btn" data-variant="outline" data-size="sm" data-editor="medium" aria-haspopup="dialog" hx-boost="false">عرض</a>
```

- الهيكل هيكل EditorDialog نفسه، والحقول بـDefinitionList.
- التذييل تضيفه الواجهة: «إغلاق» و«فتح في صفحة». يظهر «رجوع» عند فتح رابط من داخل النافذة.
- محتوى سري يحمل `data-editor-private`: لا «فتح في صفحة»، ويُمحى من الصفحة عند الإغلاق.
- الصلاحية على الخادم في كل طلب، والعرض السري يُسجَّل مرة واحدة.

لا تعرض فيها قائمة لها مرشحات أو ترقيم؛ تلك صفحة.

المصدر: `static/js/app.js` و`templates/auditlog/log_detail.html`.
