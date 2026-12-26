"""حقل سبب التصحيح في رأس التقرير الصادر: إطار ظاهر وتسمية كاملة، على العرضين واللغتين والوضعين."""
from django.urls import reverse
from django.utils import translation

from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.browser.test_journey import FAST_HASHER
from tests.ui.fixtures import build_demo_dataset

MEASURE = """input => {
  const cs = getComputedStyle(input), box = input.getBoundingClientRect(), label = input.labels[0], tag = label.getBoundingClientRect();
  return {
    border: parseFloat(cs.borderTopWidth), color: cs.borderTopColor, behind: getComputedStyle(document.body).backgroundColor,
    width: box.width, label: tag.width > 20 && label.scrollWidth <= label.clientWidth + 1 && tag.bottom <= box.top + 1,
    inside: box.left >= 0 && box.right <= document.documentElement.clientWidth,
    line: Math.max(...[...input.form.querySelectorAll('.btn')].filter(b => b.getBoundingClientRect().top < box.bottom).map(b => Math.abs(b.getBoundingClientRect().bottom - box.bottom)), 0),
    overflow: document.documentElement.scrollWidth - innerWidth,
  };
}"""


@FAST_HASHER
class ReportCorrectionFieldTests(BrowserTestCase):
    def test_reason_field_has_a_frame_and_a_whole_label(self):
        from apps.reports.models import PeriodicReport

        users = build_demo_dataset().users
        report = PeriodicReport.objects.filter(report_type="engagement_results").first()
        PeriodicReport.objects.filter(pk=report.pk).update(state="issued", created_by=users["aud1"], reviewed_by=users["sup1"], approved_by=users["head1"])
        cookie = session_cookie(users["head1"], self.live_server_url)
        for width in (1280, 390):
            for locale in ("ar", "en"):
                for dark in (False, True):
                    with self.subTest(width=width, locale=locale, dark=dark):
                        with translation.override(locale):
                            path = reverse("reports:report_detail", args=[report.pk])
                        context = self.new_context(width=width, height=844, locale=locale, dark=dark, cookies=[cookie])
                        page = context.new_page()
                        page.goto(self.live_server_url + path, wait_until="networkidle")
                        seen = page.eval_on_selector("#report-correct-reason", MEASURE)
                        context.close()
                        self.assertGreaterEqual(seen["border"], 1, "حقل بلا إطار")
                        self.assertNotEqual(seen["color"], seen["behind"])
                        self.assertTrue(seen["label"], "التسمية مخفية أو مقصوصة")
                        self.assertGreaterEqual(seen["width"], 280)
                        self.assertTrue(seen["inside"])
                        self.assertLessEqual(seen["line"], 1, "زر خارج خط الحقل")
                        self.assertLessEqual(seen["overflow"], 0)
