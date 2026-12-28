# جرد الأصول الأمامية المضمّنة (SBOM للواجهة)

ملف `deploy/sbom.json` يجرد حزم Python فقط. هذا الجدول يكمله بكل مكتبة أو خط أو حزمة رموز مضمّنة في المستودع وتُقدَّم للمتصفح
(PRD F4: كل الأصول محلية بلا CDN). أي تحديث لملف مما يلي يحدّث سطره هنا (الإصدار والبصمة) في الالتزام نفسه؛
`tests/test_review_rest_ui.py` يفشل إن تغيّرت بصمة ملف أو أُضيف ملف دون جرده.

| المكوّن | الإصدار | المسار | الترخيص | ملف الترخيص في المستودع | SHA-256 |
|---|---|---|---|---|---|
| htmx | 1.9.12 | `static/vendor/htmx.min.js` | 0BSD | غير موجود (فجوة) | `449317ade7881e949510db614991e195c3a099c4c791c24dacec55f9f4a2a452` |
| Basecoat UI (مبني بـ Tailwind CSS 4.3.5، MIT) | 1.3.0 | `static/vendor/basecoat/basecoat.css` | MIT | `static/vendor/basecoat/LICENSE-basecoat.md` | `d5d0a4d5148be2c76f5d2f89d9115a82f67a2607671e16808101b44bbcf5f366` |
| Lucide (sprite مضمّن في القالب) | 0.548.0 | `templates/components/_icons.html` | ISC | `static/vendor/lucide/LICENSE-lucide.md` | — (رموز SVG داخل القالب) |
| خط Tajawal عربي 400 | — | `static/fonts/tajawal-arabic-400.woff2` | SIL OFL 1.1 | غير موجود (فجوة) | `6c9081fd00db08800850fa7d214593aa94992be5159e97557aa60197252cb95a` |
| خط Tajawal عربي 500 | — | `static/fonts/tajawal-arabic-500.woff2` | SIL OFL 1.1 | غير موجود (فجوة) | `4255019c1cd986f7cda7869df69baf72730d61304ae14baba4acfeb13085da54` |
| خط Tajawal عربي 700 | — | `static/fonts/tajawal-arabic-700.woff2` | SIL OFL 1.1 | غير موجود (فجوة) | `fa5e72326681abee3a4952be582e1c2c2abb27932ef262610c078ce89541f919` |
| خط Tajawal لاتيني 400 | — | `static/fonts/tajawal-latin-400.woff2` | SIL OFL 1.1 | غير موجود (فجوة) | `b081f7bf790678b56a2c0502651d6873cbabc09e78fe40655df15f918b1e369b` |
| خط Tajawal لاتيني 500 | — | `static/fonts/tajawal-latin-500.woff2` | SIL OFL 1.1 | غير موجود (فجوة) | `9986de5db80ec050300f1cea25d651a5779ae62b91a39b5667ac23d0c7668cbb` |
| خط Tajawal لاتيني 700 | — | `static/fonts/tajawal-latin-700.woff2` | SIL OFL 1.1 | غير موجود (فجوة) | `de8f431c146ab1feb612cb7ced0842ae5c4e2f12067d13db0badeca73977200b` |

خارج المتصفح (للعلم، لا تُقدَّم من `static/`): خط Noto Naskh Arabic لتقارير PDF في `deploy/fonts/` (SIL OFL 1.1)،
ومعه نسختان من Tajawal لاتيني 400 و700 مطابقتان لما في الجدول أعلاه، وصورتا الشعار للتقارير في `deploy/pdf_assets/`،
وخط DejaVu Sans 2.37 للرموز في تقرير نتائج التدقيق (ترخيص Bitstream Vera/Arev، نصه في `deploy/fonts/LICENSE-DejaVu.txt`)، من الإصدار الرسمي
`https://github.com/dejavu-fonts/dejavu-fonts/releases/download/version_2_37/dejavu-fonts-ttf-2.37.tar.bz2`
(SHA-256 `fa9ca4d13871dd122f61258a80d01751d603b4d3ee14095d65453b4e846e17d7`): `DejaVuSans.ttf` ‏`7da195a74c55bef988d0d48f9508bd5d849425c1770dba5d7bfc6ce9ed848954`
و`DejaVuSans-Bold.ttf` ‏`e6476c1b80502924294eed40894c5b18e06c181444ca953e5334262df9c27724`،
وaxe-core 4.14.1 لاختبارات المتصفح فقط في `tests/ui/browser/vendor/` (MPL-2.0، ترخيصه في `AXE-LICENSE.txt`).

## فجوات مفتوحة

- **ملفات ترخيص ناقصة:** htmx (0BSD) وTajawal (OFL 1.1 يشترط إرفاق نص الترخيص مع الخط عند توزيعه). يلزم جلب النص الرسمي من المصدر
  وإضافته بجانب الملفات؛ لم يُضف هنا لأن البيئة بلا وصول للمصدر ولا يُكتب نص ترخيص من الذاكرة.
- **إصدار Tajawal:** المصدر والإصدار الدقيق للخطوط غير مسجّلين؛ يُثبَّتان عند أول تحديث.
- **`deploy/sbom.json`:** يُقترح إضافة قسم `static_assets` بالحقول أعلاه حتى يصبح SBOM واحداً آلياً (الملف خارج نطاق فرع الواجهة).

## htmx: الفرع 1.9 وخطة الترقية (قرار مالك، لم تُنفَّذ)

الإصدار المضمّن 1.9.12 من الفرع 1.x الذي صار فرع صيانة بعد صدور htmx 2. لم تُرقَّ المكتبة في هذا الفرع: الترقية تغيّر سلوكاً
يعتمد عليه `static/js/app.js` واختبارات المتصفح، وتحتاج قراراً وجولة اختبار مستقلة. ما يلزم مراجعته عند الترقية إلى 2.x:

1. إعدادات `<meta name="htmx-config">` في `components/_assets.html` (`selfRequestsOnly` صار افتراضياً، و`historyCacheSize`
   و`refreshOnHistoryMiss` و`allowEval` و`allowScriptTags`) — تُبقى صريحة كما هي.
2. معالجات الأحداث في `app.js`: `htmx:beforeSwap` (حقول `detail` و`shouldSwap`)، و`htmx:beforeProcessNode`، و`htmx:afterSettle`،
   و`htmx:confirm`، و`htmx:sendError`، واستدعاء `htmx.ajax` و`htmx.process`.
3. التعزيز `hx-boost` مع `hx-select="#main"` و`hx-select-oob` على `<body>`، وسلوك التاريخ وإعادة التحميل عند فقده.
4. طلبات `DELETE` (htmx 2 يرسل معاملاتها في عنوان الطلب) — لا يستعملها المشروع حالياً، تُتحقق عند الترقية.
5. تشغيل `tests/js/*.test.js` واختبارات المتصفح `tests/ui/browser` كاملة، ومقارنة البصمة الجديدة وتحديث هذا الجدول.
