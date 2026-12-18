"""طبقات الجداول اللاصقة بـCSS التطبيق الفعلي: رأس الجدول فوق خلايا الإجراءات اللاصقة في المتن (ملاحظة مراجعة الـPR على `aee0af0`).

الصفحة اصطناعية لكنها تحمّل tokens.css وapp.css نصاً، فيفشل الاختبار إن عادت طبقات الرأس والإجراءات إلى التعادل.
"""
from pathlib import Path

from tests.ui.browser.harness import BrowserTestCase

ROOT = Path(__file__).resolve().parents[3]
CSS = (ROOT / "static/css/tokens.css").read_text(encoding="utf-8") + (ROOT / "static/css/app.css").read_text(encoding="utf-8")


class StickyHeaderLayerTests(BrowserTestCase):
    def page(self, wrapper_class):
        rows = "".join(f"<tr><td class='col-text'>صف {i}</td><td class='col-actions'><a class='btn' data-variant='primary' data-size='sm' href='#'>عرض</a></td></tr>" for i in range(40))
        html = (f"<!doctype html><html lang='ar' dir='rtl'><body><main class='uas-main'><section class='{wrapper_class}'><table class='table'>"
                f"<thead><tr><th class='col-text' scope='col'>العمود</th><th class='col-actions' scope='col'><span class='sr-only'>إجراءات</span></th></tr></thead>"
                f"<tbody>{rows}</tbody></table></section></main></body></html>")
        pg = self.new_page(width=1000, height=700)
        pg.set_content(html)
        pg.add_style_tag(content=CSS)
        return pg

    def top_element_at_header_actions(self, pg):
        pg.evaluate("document.querySelector('.uas-tablewrap').scrollTop = 300")
        pg.wait_for_timeout(100)
        return pg.evaluate("""() => {
            const r = document.querySelector('thead .col-actions').getBoundingClientRect();
            const el = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            return {inHead: !!el.closest('thead'), tag: el.tagName, cls: el.className};
        }""")

    def test_header_actions_cell_stays_above_body_action_cells_while_scrolling(self):
        top = self.top_element_at_header_actions(self.page("uas-tablewrap uas-tablewrap--sticky"))
        self.assertTrue(top["inHead"], f"خلية إجراءات المتن حجبت رأس العمود أثناء التمرير: {top}")
