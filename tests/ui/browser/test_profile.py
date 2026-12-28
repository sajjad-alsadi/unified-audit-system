"""خيارات «تفضيلات التنبيهات» في الملف الشخصي: كل خيار في سطر مع خانته، والحفظ أسفلها (design-system/components/Field)."""
from django.urls import reverse

from apps.notifications.models import Event, NotificationPreference
from tests.base import enable_mfa, make_user
from tests.ui.browser.audit import audit_counts, run_audit
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER

MEASURE = """() => {
  const box = node => { const r = node.getBoundingClientRect(); return {left: r.left, right: r.right, top: r.top, bottom: r.bottom}; };
  const options = [...document.querySelectorAll('#notifications form input[type=checkbox]')].map(input => {
    const label = input.closest('label'), range = document.createRange();
    range.setStartAfter(input); range.setEndAfter(label.lastChild);
    return {name: label.textContent.trim(), input: box(input), label: box(label), text: box(range)};
  });
  const local = document.querySelector('#particles-toggle');
  return {options, save: box(document.querySelector('#notifications form button[type=submit]')), local: box(local.closest('label')), sharesCard: document.querySelector('#notifications').contains(local)};
}"""


@FAST_HASHER
class NotificationPreferencesTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user("prefs", "auditor")
        enable_mfa(self.user)

    def open(self, prefix="", **options):
        page = self.new_page(cookies=[session_cookie(self.user, self.live_server_url)], **options)
        page.goto(self.live_server_url + prefix + reverse("accounts:profile"), wait_until="networkidle")
        return page

    def test_one_option_per_line_with_its_box(self):
        for prefix, options in (("", {}), ("", {"width": 390, "height": 844}), ("/en", {}), ("/en", {"width": 390, "height": 844}), ("", {"dark": True})):
            phone = "width" in options
            with self.subTest(prefix=prefix, options=options):
                page = self.open(prefix, **options)
                found = page.evaluate(MEASURE)
                rows = found["options"]
                self.assertEqual(len(rows), len(Event.values))
                for row in rows:
                    middle = (row["input"]["top"] + row["input"]["bottom"]) / 2
                    self.assertTrue(row["text"]["top"] <= middle <= row["text"]["bottom"], row)
                    gap = max(row["text"]["left"] - row["input"]["right"], row["input"]["left"] - row["text"]["right"])
                    self.assertTrue(0 <= gap <= 16, row)
                    if phone:
                        self.assertGreaterEqual(row["label"]["bottom"] - row["label"]["top"], 44, row)
                self.assertLessEqual(len({round(row["input"]["left"]) for row in rows}), 1 if phone else 2)
                for index, row in enumerate(rows):
                    for other in rows[index + 1:]:
                        if round(row["input"]["left"]) == round(other["input"]["left"]):
                            self.assertGreaterEqual(other["label"]["top"], row["label"]["bottom"] - 0.5, (row, other))
                self.assertGreaterEqual(found["save"]["top"], max(row["label"]["bottom"] for row in rows))
                self.assertFalse(found["sharesCard"])
                self.assertGreater(found["local"]["top"], found["save"]["bottom"])
                self.assertEqual({name: n for name, n in audit_counts(run_audit(page, mobile=phone)).items() if n}, {})

    def test_label_toggles_and_choice_is_saved(self):
        page = self.open()
        page.locator("#notifications label", has_text="مهمة متأخرة").click()
        page.locator("#notifications form button[type=submit]").click()
        page.get_by_text("حُفظت تفضيلات التنبيهات.").first.wait_for()
        self.assertEqual(NotificationPreference.objects.get(user=self.user).disabled_events, [Event.TASK_OVERDUE])
        self.assertTrue(page.locator("#notifications input[disabled]").is_checked())
