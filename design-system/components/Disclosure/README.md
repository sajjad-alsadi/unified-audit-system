أزرار إضافة تفتح نموذجها تحتها، بلا مغادرة الصفحة ولا نافذة.

```html
<div class="uas-disclose"><details><summary class="btn" data-variant="outline">إضافة خطر</summary><form>…</form></details></div>
```

- الأزرار في صف واحد. الزر المفتوح ونموذجه يأخذان سطراً كاملاً، وتنزل بقية الأزرار تحته.
- الزر المفتوح بخلفية `color-tint` وحدّ `color-primary`، فيُعرف أي نموذج ظاهر.
- زر الفتح يسمّي الإجراء («رفع ملف»)، وزر الإرسال يؤكده («تأكيد الرفع»)، فلا يتكرر الاسم نفسه.
- لا تضع `uas-disclose` إلا حين يوجد فيها إجراء واحد على الأقل.
- يعمل بلا JavaScript لأنه `<details>` أصلي.

إجراء صف يحتاج إدخالاً وجدوله لا يتسع لنموذج: ضع `<details id="…">` في `uas-disclose` تحت الجدول، وفي الصف رابطاً `<a class="btn" data-size="sm" data-discloses href="#…">`. الرابط يفتح النموذج وينقل التركيز إليه، ويختفي النموذج عند إغلاقه. بلا JavaScript يبقى زر `details` ظاهراً تحت الجدول. مثاله سحب ملف في `templates/correspondence/entry_detail.html`.

لنموذج من حقل إلى أربعة. الأطول في EditorDialog.

المصدر: `templates/rcm/version_detail.html`.
