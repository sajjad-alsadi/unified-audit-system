"""إثبات فاحص الصفحة (G4): كل فحص يكشف عيباً اصطناعياً ولا يُزعج صفحة سليمة.

الصفحات هنا اصطناعية (set_content) بتنسيق مضمَّن في الاختبار فقط، فلا تتأثر بتغيّر CSS التطبيق؛
فحص التطبيق نفسه في test_matrix.py. (الفحوص التي تعتمد على CSS التطبيق مثل `.uas-toast` تُعرَّف هنا مؤقتاً.)
"""
from tests.ui.browser.audit import audit_counts, run_audit
from tests.ui.browser.harness import BrowserTestCase

BASE = "<!doctype html><html lang='ar' dir='rtl'><head><meta charset='utf-8'><style>body{margin:0;font:16px sans-serif}</style></head><body><main>{}</main></body></html>"


class AuditCheckProofs(BrowserTestCase):
    def audit(self, html, mobile=False, size=(1000, 700), axe=False):
        page = self.new_page(width=size[0], height=size[1])
        page.set_content(BASE.replace("{}", html, 1))
        return run_audit(page, mobile=mobile, axe=axe)

    def assertFlags(self, check, html, **kw):
        result = self.audit(html, **kw)
        self.assertIn(check, result.checks, f"الفحص {check} لم يكشف العيب الاصطناعي: {result.checks}")

    def assertClean(self, check, html, **kw):
        result = self.audit(html, **kw)
        self.assertNotIn(check, result.checks, f"الفحص {check} أزعج صفحة سليمة: {result.checks.get(check)}")

    def test_page_overflow_x(self):
        self.assertFlags("page_overflow_x", "<div style='width:3000px'>x</div>")
        self.assertClean("page_overflow_x", "<div>x</div>")

    def test_overlap_between_siblings(self):
        bad = ("<button style='position:absolute;top:10px;left:10px;width:100px;height:40px'>a</button>"
               "<button style='position:absolute;top:20px;left:50px;width:100px;height:40px'>b</button>")
        good = ("<button style='position:absolute;top:10px;left:10px;width:100px;height:40px'>a</button>"
                "<button style='position:absolute;top:80px;left:10px;width:100px;height:40px'>b</button>")
        self.assertFlags("overlap", bad)
        self.assertClean("overlap", good)

    def test_overlap_ignores_parts_clipped_by_a_scroll_container(self):
        # صف مقصوص داخل حاوية تمرير لا يُرى، فلا يُعدّ متراكباً مع زر خارج الحاوية يقع تحت مستطيله الهندسي
        clipped = ("<div style='position:absolute;top:0;left:0;width:300px;height:50px;overflow:auto'>"
                   "<div style='height:200px;position:relative'><button style='position:absolute;top:70px;left:10px;width:100px;height:40px'>مقصوص</button></div></div>"
                   "<button style='position:absolute;top:60px;left:10px;width:100px;height:40px'>خارج</button>")
        self.assertClean("overlap", clipped)
        visible_overlap = ("<div style='position:absolute;top:0;left:0;width:300px;height:100px;overflow:auto'>"
                           "<div style='height:200px;position:relative'><button style='position:absolute;top:60px;left:10px;width:100px;height:40px'>داخل</button></div></div>"
                           "<button style='position:absolute;top:70px;left:10px;width:100px;height:40px'>فوقه</button>")
        self.assertFlags("overlap", visible_overlap)

    def test_overlap_compares_line_fragments_of_wrapped_inline_elements(self):
        # عنصر مضمَّن ملتفّ على ثلاثة أسطر آخرها قصير: مستطيله الموحَّد يشمل جاره على السطر الأخير دون أن تتقاطع أسطره معه
        wrapped = ("<div dir='ltr' style='width:140px;font:16px/24px monospace'><span>aaaa bbbb cccc dddd eeee ffff gg</span> <bdi>x1</bdi></div>")
        self.assertClean("overlap", wrapped)
        real = ("<div dir='ltr' style='position:relative;width:140px;font:16px/24px monospace'><span>aaaa bbbb cccc dddd eeee ffff gg</span>"
                "<bdi style='position:absolute;top:30px;left:10px'>overlapping</bdi></div>")
        self.assertFlags("overlap", real)

    def test_overlap_ignores_closed_details_but_not_open(self):
        inner = "<button style='display:block;width:100px;height:40px'>a</button><button style='display:block;width:100px;height:40px;margin-top:-20px'>b</button>"
        self.assertClean("overlap", f"<details><summary>s</summary>{inner}</details>")
        self.assertFlags("overlap", f"<details open><summary>s</summary>{inner}</details>")

    def test_overlap_ignores_decorative_elements(self):
        deco = ("<div aria-hidden='true' style='position:absolute;top:0;left:0;width:200px;height:200px'>•</div>"
                "<button style='position:absolute;top:10px;left:10px;width:100px;height:40px'>a</button>")
        self.assertClean("overlap", deco)

    def test_clipped_text_without_tooltip(self):
        text = "نص طويل جداً يتجاوز عرض الحاوية بكثير ولا يظهر كاملاً"
        self.assertFlags("clipped_text", f"<div style='width:50px;overflow:hidden;white-space:nowrap'>{text}</div>")
        self.assertClean("clipped_text", f"<div title='{text}' style='width:50px;overflow:hidden;white-space:nowrap'>{text}</div>")
        self.assertClean("clipped_text", "<div style='width:300px;overflow:hidden;white-space:nowrap'>قصير</div>")

    def test_fixed_element_outside_viewport(self):
        self.assertFlags("fixed_outside_viewport", "<div style='position:fixed;left:-500px;width:200px;height:50px;bottom:0'>x</div>")
        self.assertClean("fixed_outside_viewport", "<div style='position:fixed;left:100px;width:200px;height:50px;bottom:0'>x</div>")

    def test_floating_probe_measures_toast_position(self):
        # التوست المسبَّر يقيس موضع `.uas-toast`: خارج الإطار = عيب (خطأ RTL المعروف)، ومركَّز = سليم
        css = "<style>.uas-toast{position:fixed;bottom:0;width:200px;height:40px;%s}</style>"
        self.assertFlags("floating_probe_outside_viewport", css % "left:-300px")
        self.assertClean("floating_probe_outside_viewport", css % "left:100px")

    def test_touch_targets_only_on_mobile(self):
        small = "<button style='width:30px;height:30px'>x</button>"
        self.assertFlags("touch_target_small", small, mobile=True, size=(390, 700))
        self.assertClean("touch_target_small", small, mobile=False)
        self.assertClean("touch_target_small", "<button style='width:48px;height:48px'>x</button>", mobile=True, size=(390, 700))

    def test_control_too_short(self):
        self.assertFlags("control_too_short", "<select style='height:18px'><option>أ</option></select>")
        self.assertClean("control_too_short", "<select style='height:36px'><option>أ</option></select>")

    def test_field_too_wide(self):
        self.assertFlags("field_too_wide", "<input type='text' style='width:900px'>")
        self.assertFlags("field_too_wide", "<select style='width:900px'><option>أ</option></select>")
        self.assertFlags("field_too_wide", "<textarea style='width:900px'></textarea>")
        self.assertFlags("field_too_wide", "<input type='date' style='width:400px'>")
        self.assertClean("field_too_wide", "<input type='text' style='width:500px'><textarea style='width:770px'></textarea><input type='date' style='width:200px'>")

    def test_full_row_field_of_a_form_section_may_fill_its_card(self):
        section = "<fieldset class='uas-formsec'><div class='uas-fields'><div class='field'><input type='text' {}></div></div></fieldset>"
        self.assertClean("field_too_wide", section.format("data-wide style='width:728px;max-width:none'"))
        self.assertFlags("field_too_wide", section.format("style='width:728px;max-width:none'"))
        self.assertFlags("field_too_wide", section.format("data-wide style='width:900px;max-width:none'"))

    def test_field_too_wide_ignores_filters_cells_and_otp(self):
        wide = "style='width:900px'"
        for wrapper in ("<div class='uas-filters'>{}</div>", "<table><tr><td>{}</td></tr></table>", "<div class='uas-otp'>{}</div>"):
            self.assertClean("field_too_wide", wrapper.replace("{}", f"<input type='text' {wide}>"))

    def test_control_height_off_scale(self):
        self.assertFlags("control_height_off_scale", "<select style='height:36px'><option>أ</option></select>")
        self.assertFlags("control_height_off_scale", "<input type='text' style='height:21px'>")
        self.assertFlags("control_height_off_scale", "<button class='btn' style='height:28px'>x</button>")
        self.assertClean("control_height_off_scale", "<button class='btn' style='box-sizing:border-box;height:40px'>x</button><button class='btn' style='box-sizing:border-box;height:32px'>y</button><input type='text' style='box-sizing:border-box;height:40px'><select style='box-sizing:border-box;height:44px'><option>أ</option></select>")

    def test_control_height_ignores_cells_otp_and_non_single_line_controls(self):
        odd = "style='height:21px'"
        for html in (f"<table><tr><td><input type='text' {odd}></td></tr></table>", f"<div class='uas-otp'><input type='text' {odd}></div>", f"<input type='checkbox' {odd}>", "<textarea style='height:90px'></textarea>"):
            self.assertClean("control_height_off_scale", html)

    def test_destructive_next_to_primary(self):
        near = "<button class='btn' data-variant='primary'>حفظ</button><button class='btn' data-variant='destructive'>حذف</button>"
        far = "<div style='display:flex'><button class='btn' data-variant='primary'>حفظ</button><span style='flex:1'></span><button class='btn' data-variant='destructive'>حذف</button></div>"
        self.assertFlags("destructive_next_to_primary", near)
        self.assertClean("destructive_next_to_primary", far)
        self.assertClean("destructive_next_to_primary", "<button class='btn' data-variant='outline'>إلغاء</button><button class='btn' data-variant='destructive'>حذف</button>")

    def test_primary_not_first_in_form_actions(self):
        # الصفحة الاصطناعية RTL: أول عنصر في DOM هو الأقصى يميناً (بداية السطر)
        bad = "<form><a class='btn' data-variant='outline' href='#'>إلغاء</a><button class='btn' data-variant='primary'>حفظ</button></form>"
        good = "<form><button class='btn' data-variant='primary'>حفظ</button><a class='btn' data-variant='outline' href='#'>إلغاء</a></form>"
        self.assertFlags("primary_not_first", bad)
        self.assertClean("primary_not_first", good)
        self.assertClean("primary_not_first", "<form><button class='btn' data-variant='primary'>حفظ</button></form>")
        self.assertClean("primary_not_first", "<form class='uas-filters'><a class='btn' data-variant='outline' href='#'>تصفير</a><button class='btn' data-variant='primary'>تطبيق</button></form>")

    def test_control_without_border(self):
        self.assertFlags("control_without_border", "<select style='border:0'><option>أ</option></select>")
        self.assertFlags("control_without_border", "<input type='date' style='border:0'>")
        self.assertFlags("control_without_border", "<table><tr><td><select style='border:none'><option>أ</option></select></td></tr></table>")
        self.assertClean("control_without_border", "<select style='border:1px solid #888'><option>أ</option></select><input type='text' style='border:1px solid #888'>")

    def test_control_without_border_ignores_non_text_controls_and_otp(self):
        for html in ("<input type='checkbox' style='border:0'>", "<input type='radio' style='border:0'>", "<input type='hidden'>", "<div class='uas-otp'><input type='text' style='border:0'></div>"):
            self.assertClean("control_without_border", html)

    def test_multiple_primary_buttons(self):
        css = "<style>:root{--color-primary:#127d8e}.p{background:#127d8e;color:#fff;border:0;padding:8px}</style>"
        self.assertFlags("multiple_primary_buttons", css + "<button class='p'>أ</button><button class='p'>ب</button>")
        self.assertClean("multiple_primary_buttons", css + "<button class='p'>أ</button><button>ب</button>")

    def test_table_cut_by_narrow_wrapper(self):
        table = "<table style='width:600px'><thead><tr><th>أ</th></tr></thead><tbody><tr><td>x</td></tr></tbody></table>"
        self.assertFlags("table_cut", f"<div class='uas-tablewrap' style='overflow-x:auto;width:200px'>{table}</div>")
        self.assertClean("table_cut", f"<div class='uas-tablewrap' style='overflow-x:auto;width:900px'>{table}</div>")

    def test_table_cut_counts_only_scrolling_tables_without_an_edge_shadow_affordance(self):
        wide = "<table style='width:900px'><tr><td>x</td></tr></table>"
        plain = f"<div class='uas-tablewrap' style='width:300px;overflow-x:auto'>{wide}</div>"
        shadowed = f"<div class='uas-tablewrap' style='width:300px;overflow-x:auto;background:linear-gradient(to right,red,transparent) left/20px 100% no-repeat scroll'>{wide}</div>"
        self.assertFlags("table_cut", plain)
        self.assertClean("table_cut", shadowed)

    def test_table_actions_hidden_when_the_scrolling_table_loses_its_actions_column(self):
        sticky = "<td class='col-actions' style='position:sticky;inset-inline-end:0;background:#fff'>تعديل</td>"
        wrap = "<div class='uas-tablewrap' style='width:300px;overflow-x:auto;background:linear-gradient(to right,red,transparent) left/20px 100% no-repeat scroll'><table>{}</table></div>"
        hidden = wrap.format("<tr><td style='min-width:700px'>x</td><td class='col-actions'>تعديل</td></tr>")
        pinned = wrap.format(f"<tr><td style='min-width:700px'>x</td>{sticky}</tr>")
        self.assertFlags("table_actions_hidden", hidden)
        self.assertClean("table_actions_hidden", pinned)

    def test_table_stretched_columns(self):
        rows = "<thead><tr><th>أ</th><th>ب</th></tr></thead><tbody><tr><td>x</td><td>y</td></tr></tbody>"
        self.assertFlags("table_stretched_columns", f"<table style='width:1000px;table-layout:fixed'>{rows}</table>")
        self.assertClean("table_stretched_columns", f"<table>{rows}</table>")

    def test_screen_reader_only_table_is_not_measured(self):
        rows = "<thead><tr><th>أ</th><th>ب</th></tr></thead><tbody><tr><td>x</td><td>y</td></tr></tbody>"
        self.assertClean("table_stretched_columns", f"<table class='sr-only' style='width:1000px;table-layout:fixed'>{rows}</table>")

    def test_stretched_column_is_judged_against_its_header_text_too(self):
        # عمود رأسه طويل ومحتواه شرطة: عرضه يحدده الرأس فلا يُعدّ ممتداً (كان يُعدّ لأن المقارنة بالمحتوى وحده)
        head = "عنوان عمود طويل جداً يحدد العرض"
        sparse = f"<table style='width:auto'><thead><tr><th>{head}</th></tr></thead><tbody><tr><td>—</td></tr></tbody></table>"
        self.assertClean("table_stretched_columns", sparse)
        stretched = f"<table style='width:1000px;table-layout:fixed'><thead><tr><th>{head}</th><th>ب</th></tr></thead><tbody><tr><td>—</td><td>y</td></tr></tbody></table>"
        self.assertFlags("table_stretched_columns", stretched)

    def test_flexible_columns_are_exempt_from_stretched_by_design_but_others_are_not(self):
        # عمود النص الأول (والأعمدة col-long) يمتص فائض الجدول بالتصميم؛ أي عمود آخر ممتد يبقى مخالفة
        wide = "style='width:1000px;table-layout:fixed'"
        flex_first = f"<table {wide}><thead><tr><th class='col-text'>أ</th><th class='col-id' style='width:50px'>ب</th></tr></thead><tbody><tr><td class='col-text'>x</td><td class='col-id'>y</td></tr></tbody></table>"
        self.assertClean("table_stretched_columns", flex_first)
        long_col = f"<table {wide}><thead><tr><th class='col-long'>أ</th><th class='col-id' style='width:50px'>ب</th></tr></thead><tbody><tr><td class='col-long'>x</td><td class='col-id'>y</td></tr></tbody></table>"
        self.assertClean("table_stretched_columns", long_col)
        second_text = f"<table {wide}><thead><tr><th class='col-text' style='width:50px'>أ</th><th class='col-text'>ب</th></tr></thead><tbody><tr><td class='col-text'>x</td><td class='col-text'>y</td></tr></tbody></table>"
        self.assertFlags("table_stretched_columns", second_text)
        small_stretched = f"<table {wide}><thead><tr><th class='col-text' style='width:50px'>أ</th><th class='col-status'>ب</th></tr></thead><tbody><tr><td class='col-text'>x</td><td class='col-status'>y</td></tr></tbody></table>"
        self.assertFlags("table_stretched_columns", small_stretched)

    def test_card_cell_squeezed(self):
        # في وضع البطاقات (صف كتلي) يجب أن تملأ الخلية سطر البطاقة؛ width:1% الموروث من نظام الأعمدة يعصرها (ملاحظة مراجعة الـPR على `7e08683`)
        card = "<table class='uas-cards' style='width:300px'><tbody><tr style='display:block;width:300px'>{}</tr></tbody></table>"
        self.assertFlags("card_cell_squeezed", card.format("<td style='display:flex;width:1%'>x</td>"))
        self.assertClean("card_cell_squeezed", card.format("<td style='display:flex'>x</td>"))
        # خلية تحديد الصفوف ضيقة بالتصميم
        self.assertClean("card_cell_squeezed", card.format("<td class='uas-bulk-col' style='display:flex;width:10%'>x</td>"))
        # جدول سطح المكتب (بلا uas-cards) لا يُفحص
        self.assertClean("card_cell_squeezed", "<table style='width:300px'><tbody><tr style='display:block;width:300px'><td style='display:flex;width:1%'>x</td></tr></tbody></table>")

    def test_axe_reports_serious_violations(self):
        result = self.audit("<img src='x.png'><a href='#'></a>", axe=True)
        self.assertTrue(any(k.startswith("axe:") for k in result.checks), result.checks)

    def test_counts_helper(self):
        result = self.audit("<div style='width:3000px'>x</div>")
        self.assertEqual(audit_counts(result)["page_overflow_x"], 1)
