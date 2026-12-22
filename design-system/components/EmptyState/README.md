الحالة الفارغة لكل قائمة: تقول لماذا هي فارغة وما الخطوة التالية.

```django
{% include "components/empty_state.html" with text=t action_url=url action_label=l %}
{% include "components/empty_state.html" with text=t variant="filtered" clear_url=url %}
```

- فراغ أول: جملة واحدة، وزر الخطوة الأولى لمن يملك الصلاحية فقط.
- فراغ بعد التصفية: `variant="filtered"` مع «مسح الفلاتر». لا تعرض زر الإنشاء هنا.
- الجملة 700 بـ`color-text`، والتلميح تحتها بـ`muted-foreground`.
- صياغة الحالتين مختلفة، كي لا يظن المستخدم أن بياناته ضاعت.

لا تكتب «لا توجد بيانات» وحدها، ولا تستبدل أيقونة الشعار برسم آخر.
