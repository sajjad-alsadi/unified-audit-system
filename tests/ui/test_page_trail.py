"""رابط الرجوع ومسار التنقل (tasks/plan-ui-actions-back-nav.md، المرحلتان 1 و2).

كل صفحة داخلية فيها رابط رجوع واحد يسمّي وجهته، ووجهته وكل حلقات المسار تُجيب 200 للدور نفسه.
"""
import re
from html import unescape

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings

from tests.ui.browser.sessions import session_cookie
from tests.ui.fixtures import build_demo_dataset
from tests.ui.matrix import ROLE_ORDER, matrix_plan

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
BACK = re.compile(r'<a class="uas-back" href="([^"]+)">(.*?)</a>', re.S)
CRUMBS = re.compile(r'<nav class="uas-topbar__crumbs".*?</nav>', re.S)


def text(html):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


@FAST_HASHER
class PageTrailTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.plan = matrix_plan(build_demo_dataset())
        cls.pages = list(cls.crawl())  # زحف واحد تتشاركه الاختبارات

    @staticmethod
    def client_for(username):
        cookie = session_cookie(get_user_model().objects.get(username=username), "http://testserver")
        client = Client()
        client.cookies[cookie["name"]] = cookie["value"]
        return client

    @classmethod
    def crawl(cls):
        """(الدور، الصفحة، HTML) لكل صفحة تُجيب 200 لكل دور."""
        for role in ROLE_ORDER:
            client = cls.client_for(role)
            for item in cls.plan:
                response = client.get(item.path)
                if response.status_code == 200 and response["Content-Type"].startswith("text/html"):
                    yield role, item, response.content.decode()

    def test_every_inner_page_links_back_to_a_page_its_reader_can_open(self):
        seen, status, clients = set(), {}, {role: self.client_for(role) for role in ROLE_ORDER}
        for role, item, html in self.pages:
            with self.subTest(page=item.key, role=role):
                links = BACK.findall(html)
                inner = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}|/new/|/edit/", item.path)
                self.assertEqual(len(links), 1) if inner else self.assertLessEqual(len(links), 1)
                self.assertEqual(html.count("عودة إلى") + html.count("العودة إلى"), 0, "رابط رجوع خارج الموضع الموحّد")
                for href, label in links:
                    self.assertRegex(text(label), r"^رجوع إلى \S")
                    self.assertNotEqual(href.split("?")[0], item.path)
                    if (role, href) not in status:
                        status[role, href] = clients[role].get(unescape(href)).status_code
                    self.assertEqual(status[role, href], 200, href)
                    if role == "client1":
                        self.assertNotIn("/engagements/", href)
                    seen.add(item.route_key)
        for route in ("workpapers:workpaper_detail", "findings:finding_detail", "responses:response_detail", "rcm:failure_report", "auditlog:object_history", "periodic_review:advance"):
            self.assertIn(route, seen)

    def test_breadcrumb_names_the_parents_and_never_ends_with_a_separator(self):
        status, clients = {}, {role: self.client_for(role) for role in ROLE_ORDER}
        for role, item, html in self.pages:
            with self.subTest(page=item.key, role=role):
                crumbs = CRUMBS.search(html)[0]
                last = re.findall(r"<(?:a|span)\b[^>]*>.*?</(?:a|span)>", crumbs, re.S)[-1]
                self.assertNotIn("uas-topbar__sep", last)
                self.assertTrue(text(last))
                back = BACK.findall(html)
                if back:
                    self.assertIn(f'href="{back[0][0]}"', last)
                for href in re.findall(r'href="([^"]+)"', crumbs):
                    if (role, href) not in status:
                        status[role, href] = clients[role].get(unescape(href)).status_code
                    self.assertEqual(status[role, href], 200, href)

    def test_engagement_pages_return_to_the_tab_they_came_from(self):
        client = self.client_for("head1")
        paths = {i.route_key: i.path for i in reversed(self.plan)}
        for route, tab in (("workpapers:workpaper_detail", "workpapers"), ("findings:finding_detail", "findings"), ("tasks:task_edit", "tasks"), ("engagements:work_program", "program")):
            with self.subTest(route=route):
                href, _ = BACK.findall(client.get(paths[route]).content.decode())[0]
                self.assertRegex(href, rf"^/engagements/[0-9a-f-]+/\?tab={tab}$")

    def test_english_path_is_translated(self):
        path = next(i.path for i in self.plan if i.route_key == "workpapers:workpaper_detail")
        html = self.client_for("head1").get(f"/en{path}").content.decode()
        href, label = BACK.findall(html)[0]
        self.assertTrue(href.startswith("/en/engagements/"))
        self.assertRegex(text(label), r"^Back to Engagement ")
        self.assertIsNone(re.search(r"[\u0600-\u06ff]", text(CRUMBS.search(html)[0])))

    def test_a_refused_page_has_no_back_link_and_reveals_nothing(self):
        path = next(i.path for i in self.plan if i.route_key == "findings:finding_detail")
        response = self.client_for("client1").get(path)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("uas-back", response.content.decode())
        self.assertNotIn("/engagements/", response.content.decode())


class StoredCodeLabelTests(TestCase):
    def test_bdi_shows_dates_in_the_display_format_and_local_time(self):
        import datetime

        from django.utils import translation

        from apps.core.templatetags.ui import bdi

        moment = datetime.datetime(2026, 3, 7, 21, 5, 38, 131973, tzinfo=datetime.timezone.utc)
        for lang in ("ar", "en"):
            with translation.override(lang):
                self.assertEqual(bdi(moment), "<bdi>2026/03/08 00:05</bdi>")  # بغداد = UTC+3
                self.assertEqual(bdi(datetime.date(2026, 3, 7)), "<bdi>2026/03/07</bdi>")
                self.assertEqual(bdi(1234), "<bdi>1234</bdi>")

    def test_breadcrumb_names_the_current_item_of_an_app_with_several(self):
        from apps.core.navigation import label_for_app

        self.assertEqual(str(label_for_app("retention", "requests")), "طلبات الإتلاف")
        self.assertEqual(str(label_for_app("retention", "records")), "سجل الإتلاف")

    def test_classification_codes_are_shown_as_words(self):
        from apps.core.templatetags.ui import classification_label

        self.assertEqual(str(classification_label("secret")), "سري")
        self.assertEqual(str(classification_label("limited_distribution")), "محدود التداول")
        self.assertEqual(classification_label("قيمة أخرى"), "قيمة أخرى")
