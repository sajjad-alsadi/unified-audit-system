"""حارس البيانات غير المحفوظة في كل نموذج صفحة كامل (tasks/plan-dirty-guard.md §4).

الخطر الرئيسي إنذار كاذب: حقل تعدّله سكربتات الصفحة عند التحميل (قناع التواريخ، عدّاد الأحرف) فيصير `value ≠ defaultValue` والمستخدم لم يكتب شيئاً.
لذلك يُقاس بالمتصفح لكل نموذج: بلا لمس ← لا تغيير، وبعد تعديل حقل ← تغيير.
"""
import os
import tempfile

from django.contrib.auth import get_user_model
from django.test import override_settings

from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.fixtures import build_demo_dataset
from tests.ui.matrix import ROLE_ORDER, landed_on_requested, matrix_plan

# مفاتيح المسارات لكل القوالب الـ17 الوارثة لـlayouts/form.html (النماذج الستة المحروسة أصلاً للقياس المرجعي)
FORM_ROUTES = [
    "accounts:admin_user_create", "accounts:password_change", "findings:recommendation_edit",
    "periodic_review:create", "periodic_review:edit", "reports:annual_opinion_write", "reports:report_create",
    "reports:report_details_edit",
    "universe:assessment_create", "universe:entity_create", "universe:entity_edit", "workpapers:workpaper_create",
    "workpapers:workpaper_edit", "sampling:run_create", "txn_analysis:import_create",
    "engagements:engagement_create", "planning:item_create", "planning:plan_create", "tasks:task_create",
    "findings:finding_create", "responses:response_create",
]

# يعدّل أول حقل صالح داخل نموذج محروس ويعيد نوعه (أو null)
EDIT_JS = """() => {
  const form = document.querySelector('form[data-dirty-guard]');
  if (!form) return 'no-form';
  const textLike = form.querySelector('textarea:not([readonly]):not([disabled]), input:not([readonly]):not([disabled]):is([type=text],[type=search],[type=email],[type=url],[type=tel],[type=password],:not([type]))');
  if (textLike) {
    // حقل التاريخ بقناع يمحو القيمة غير الصالحة؛ فيُكتب فيه تاريخ صالح كما يفعل المستخدم
    textLike.value = /yyyy/i.test(textLike.placeholder || '') ? '2026/01/15' : 'x';
    textLike.dispatchEvent(new Event('input', {bubbles: true})); return 'text';
  }
  const num = form.querySelector('input[type=number]:not([readonly]):not([disabled])');
  if (num) { num.value = '7'; num.dispatchEvent(new Event('input', {bubbles: true})); return 'number'; }
  for (const sel of form.querySelectorAll('select:not([disabled])')) {
    if (sel.options.length > 1) { sel.selectedIndex = sel.selectedIndex === 0 ? 1 : 0; sel.dispatchEvent(new Event('change', {bubbles: true})); return 'select'; }
  }
  return form.querySelector('input[type=file]') ? 'file' : null;
}"""


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DirtyGuardFormsTests(BrowserTestCase):
    def setUp(self):
        self.d = build_demo_dataset()
        users = get_user_model().objects
        self.cookies = {name: session_cookie(users.get(username=name), self.live_server_url) for name in ROLE_ORDER}
        self.plan = {}
        for item in matrix_plan(self.d):
            self.plan.setdefault(item.route_key, item)
        self.pages = {}

    def _page(self, role):
        if role not in self.pages:
            ctx = self.new_context(width=1400, height=900, locale="ar", dark=False, cookies=[self.cookies[role]])
            self.pages[role] = ctx.new_page()
        return self.pages[role]

    def _open(self, key):
        item = self.plan.get(key)
        self.assertIsNotNone(item, f"المسار {key} غير موجود في مصفوفة التغطية")
        for role in ROLE_ORDER:
            page = self._page(role)
            response = page.goto(f"{self.live_server_url}{item.path}", wait_until="networkidle")
            page.evaluate("document.fonts.ready.then(() => true)")
            page.wait_for_timeout(200)
            if response and response.status == 200 and landed_on_requested(item.path, page.url, ""):
                return page
        self.fail(f"لا دور يفتح {key}")

    def test_every_form_is_clean_when_untouched_and_dirty_once_edited(self):
        for key in FORM_ROUTES:
            with self.subTest(route=key):
                page = self._open(key)
                self.assertTrue(page.evaluate("!!document.querySelector('form[data-dirty-guard]')"), "النموذج بلا حارس")
                self.assertFalse(page.evaluate("UAS.hasUnsavedChanges()"), "إنذار كاذب: النموذج لم يُلمس")
                kind = page.evaluate(EDIT_JS)
                if kind == "file":
                    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as handle:
                        handle.write(b"a,b\n1,2\n")
                    try:
                        page.set_input_files("form[data-dirty-guard] input[type=file]", handle.name)
                    finally:
                        os.unlink(handle.name)
                self.assertIsNotNone(kind, "لا حقل صالح للتعديل في النموذج")
                self.assertTrue(page.evaluate("UAS.hasUnsavedChanges()"), f"التعديل ({kind}) لم يُعدّ تغييراً غير محفوظ")

    def test_leaving_an_edited_form_asks_and_staying_keeps_the_data(self):
        page = self._open("universe:entity_create")
        page.evaluate(EDIT_JS)
        native = []
        page.on("dialog", lambda d: (native.append(d.message), d.dismiss()))
        before = page.url
        page.click(".uas-nav a[href='/tasks/']")
        page.wait_for_selector("#uas-confirm[open]", timeout=3000)
        self.assertEqual(native, [], "نافذة المتصفح الأصلية يجب ألا تظهر (التحذير داخل النظام)")
        page.click("#uas-confirm [data-confirm-cancel]")
        page.wait_for_timeout(300)
        self.assertEqual(page.url, before)
