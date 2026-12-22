أزرار إضافة تفتح نموذجها تحتها، بلا مغادرة الصفحة ولا نافذة.

```html
<div class="uas-disclose"><details><summary class="btn" data-variant="outline">إضافة خطر</summary><form>…</form></details></div>
```

- الأزرار في صف واحد. الزر المفتوح ونموذجه يأخذان سطراً كاملاً، وتنزل بقية الأزرار تحته.
- الزر المفتوح بخلفية `color-tint` وحدّ `color-primary`، فيُعرف أي نموذج ظاهر.
- يعمل بلا JavaScript لأنه `<details>` أصلي.

لنموذج من حقل إلى أربعة. الأطول في EditorDialog.

المصدر: `templates/rcm/version_detail.html`.
