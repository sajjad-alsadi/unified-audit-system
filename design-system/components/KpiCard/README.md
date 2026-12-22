بطاقة مؤشر: تسمية ورقم، ومعهما شريط أو تلميح عند الحاجة.

```django
{% include "components/kpi_card.html" with label=l value=v percent=75 hint=h icon="calendar-days" %}
```

- `label` و`value` أساسيان. `percent` يرسم شريطاً، و`hint` يقول ما المقام أو الهدف.
- `tone="danger"` فقط حين يحتاج الرقم إلى تدخل. الصفر لا يكون أحمر.
- القيمة بنمط `kpi-value`. ضع النسبة أو الكسر داخل `<bdi>`.
- اجمعها في `uas-kpis`: أعمدة لا تقل عن 13.5rem، وعمودان عند 640px فأقل.

- الأيقونة بـ`muted-foreground` وبلا بلاطة، فيبقى الرقم أثقل ما في البطاقة. التسمية تحجز سطرها فتستوي الأرقام في الصف كله.

لا تضف خطاً مصغّراً ولا سهماً ولا لوناً لكل بطاقة.

المصدر: `templates/components/kpi_card.html`.
