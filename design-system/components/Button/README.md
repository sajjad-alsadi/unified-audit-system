زر الإجراء بأربع درجات فقط: `primary` و`outline` و`ghost` و`destructive`.

```html
<button class="btn" data-variant="primary">حفظ الملاحظة</button>
```

- صرّح بـ`data-variant` دائماً. الزر بلا درجة يظهر محايداً كي لا يصير رئيسياً بالنسيان.
- استعمل `primary` مرة واحدة في الشاشة، وضعه أول المجموعة عند بداية السطر (يميناً في العربية)، ثم الثانوي بـ`outline`، ثم ActionMenu، ثم `destructive` آخراً.
- `destructive` سطح `color-danger` مخفف ونصه `color-danger`، فلا ينافس الرئيسي الممتلئ.
- أبعِد `destructive` عن الرئيسي بمقدار `space-4` على الأقل.
- الارتفاع `control-h`، و`data-size="sm"` بارتفاع `control-h-sm` داخل الجداول إلزاماً، ولا يقل الارتفاع ولا العرض عن `touch-min` عند 640px فأقل.
- عند الإرسال عطّل الزر وأظهر `uas-btn-spinner` مع فعل جارٍ: «جارٍ الرفع…». السمة `data-loading` على النموذج تفعل ذلك.

لا تستعمل `secondary` ولا `link`؛ كلتاهما ملغاة. لا تكتب «موافق» أو «نعم»؛ سمِّ الفعل: «اعتماد التقرير».

المصدر: `static/css/app.css` (`.btn`) فوق Basecoat.
