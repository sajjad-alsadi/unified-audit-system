# قائمة تنفيذ اعتماد أيقونات Lucide

## المرحلة 1: المورد
- [x] المهمة 1 (S): sprite Lucide v0.548.0 بأسماء رسمية في `templates/components/_icons.html`
- [x] المهمة 2 (S): `static/vendor/lucide/LICENSE-lucide.md` (ISC)

## المرحلة 2: مكوّن الاستهلاك
- [x] المهمة 3 (S): `templates/components/icon.html` مع علم `flip`
- [x] المهمة 4 (S): CSS `.uas-icon` + انعكاس RTL (بصري.10.1)

## المرحلة 3: base.html
- [x] المهمة 5 (M): استبدال 17 مرجعًا وفق جدول الخطة وتفريق المكرّر

## المرحلة 4: حارس الاختبار
- [x] المهمة 6 (M): `tests/test_icons.py` (مراجع بلا رمز، تكرار، `<use>` مباشر، تصيير فعلي)

## المرحلة 5: الإغلاق
- [x] المهمة 7 (S): DESIGN.md + CHANGELOG.md + README.md
- [x] المهمة 8 (S): الحزمة الكاملة + check + makemigrations --check ثم Draft PR
