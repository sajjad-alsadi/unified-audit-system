شارة حالة السجل: كبسولة هادئة بنقطة ونص.

```django
{% load ui %}{% status_badge engagement.status engagement.get_status_display %}
```

| الدرجة | متى | مثال |
|---|---|---|
| `primary` | جارٍ أو نافذ | قيد التنفيذ، معتمد، صادر |
| `outline` | ينتظر خطوة | مخططة، قيد المراجعة |
| `secondary` | منتهٍ أو خامل | مكتملة، ملغاة، مسودة |
| `destructive` | متعثر | محجوبة، مُرتجعة، مرفوضة |
| `warning` | مقيَّد | مقفل |

مرّر قيمة الحالة لا الدرجة؛ الربط في `STATUS_VARIANTS`. «متأخرة» علامة محسوبة تُضاف بجانب الحالة بدرجة `destructive`، وليست حالة.

المصدر: `apps/core/templatetags/ui.py`.
