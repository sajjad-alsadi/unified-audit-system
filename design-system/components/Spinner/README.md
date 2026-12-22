حلقة انتظار مع نص يسمّي العملية.

`{% include "components/spinner.html" with text="جارٍ الحفظ" %}`، ومع `htmx=1` يظهر أثناء الطلب فقط. داخل الأزرار استعمل `uas-btn-spinner`.

للقوائم والمخططات استعمل Skeleton. تتوقف الحركة مع `prefers-reduced-motion`.
