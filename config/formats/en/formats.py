# صيغ إدخال التاريخ: قائمة مغلقة (PRD F5، tasks/plan-ui-auth-forms.md §2.2). `yyyy/mm/dd` للعرض والإدخال وISO للتوافق مع الروابط
# والتصديرات القائمة؛ بلا `%m/%d/%Y` الأمريكية الملتبسة التي تقبلها إعدادات Django الافتراضية. ما سواهما يُرفض (فشل مغلق).
DATE_INPUT_FORMATS = ["%Y/%m/%d", "%Y-%m-%d"]

# صيغ العرض (PRD F5، و-04): كل تاريخ يُطبع بلا مرشّح صريح ({{ obj.created_at }}) يظهر yyyy/mm/dd بأرقام لاتينية في اللغتين،
# بدل «7 مارس، 2026» أو «07‏/03‏/2026» الافتراضية في Django. يطابق الصيغ الصريحة المستعملة في القوالب (date:"Y/m/d").
DATE_FORMAT = "Y/m/d"
SHORT_DATE_FORMAT = "Y/m/d"
DATETIME_FORMAT = "Y/m/d H:i"
SHORT_DATETIME_FORMAT = "Y/m/d H:i"
