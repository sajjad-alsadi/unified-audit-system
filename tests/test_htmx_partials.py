"""التنقل المعزَّز (HX-Boosted) يريد الصفحة كاملة؛ طلب جزء النتائج وحده (مرشح/ترقيم) يبقى جزءاً (P3-ب، tasks/plan-ui-shell-interaction.md)."""
from django.test import Client, SimpleTestCase, RequestFactory, override_settings
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.core.htmx import is_partial_request
from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now

FAST = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])

LIST_PAGES = (
    ("tasks:my_tasks", 'id="tasks-results"'),
    ("universe:entity_list", 'id="entity-results"'),
    ("auditlog:list", 'id="log-results"'),
    ("periodic_review:list", 'id="review-results"'),
)


class PartialRequestRuleTests(SimpleTestCase):
    def req(self, **headers):
        return RequestFactory().get("/", **{f"HTTP_{k.upper().replace('-', '_')}": v for k, v in headers.items()})

    def test_plain_request_is_not_partial(self):
        self.assertFalse(is_partial_request(self.req()))

    def test_htmx_request_is_partial(self):
        self.assertTrue(is_partial_request(self.req(**{"HX-Request": "true"})))

    def test_boosted_request_is_not_partial(self):
        self.assertFalse(is_partial_request(self.req(**{"HX-Request": "true", "HX-Boosted": "true"})))


@FAST
class ListViewsServeFullPageToBoostedNavigationTests(BaseUserTestCase):
    @classmethod
    def setUpTestData(cls):
        SeedRoles().handle()

    def setUp(self):
        user = make_user("boosthead", "head")
        enable_mfa(user)
        self.client = Client()
        self.client.post(reverse("accounts:login"), {"username": "boosthead", "password": TEST_PASSWORD})
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(User.objects.get(pk=user.pk))})

    def get(self, name, **headers):
        return self.client.get(reverse(name), **{f"HTTP_{k.upper().replace('-', '_')}": v for k, v in headers.items()})

    def test_boosted_navigation_gets_the_whole_shell(self):
        for name, marker in LIST_PAGES:
            with self.subTest(view=name):
                html = self.get(name, **{"HX-Request": "true", "HX-Boosted": "true"}).content.decode()
                self.assertIn('id="shell"', html)
                self.assertIn(marker, html)

    def test_filter_request_still_gets_only_the_fragment(self):
        for name, marker in LIST_PAGES:
            with self.subTest(view=name):
                html = self.get(name, **{"HX-Request": "true"}).content.decode()
                self.assertNotIn('id="shell"', html)

    def test_plain_navigation_gets_the_whole_shell(self):
        for name, marker in LIST_PAGES:
            with self.subTest(view=name):
                self.assertIn('id="shell"', self.get(name).content.decode())


@FAST
class SessionExpiryDuringBoostedNavigationTests(BaseUserTestCase):
    """انتهاء الجلسة أثناء تنقل معزَّز: HX-Redirect إلى الدخول مع حفظ الوجهة (GET فقط)، وبقية طلبات HTMX كما كانت."""

    @classmethod
    def setUpTestData(cls):
        SeedRoles().handle()

    def setUp(self):
        from datetime import timedelta

        from django.conf import settings
        from django.utils import timezone

        from apps.accounts.models import UserSession

        user = make_user("boostexp", "head")
        enable_mfa(user)
        self.client = Client()
        self.client.post(reverse("accounts:login"), {"username": "boostexp", "password": TEST_PASSWORD})
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(User.objects.get(pk=user.pk))})
        UserSession.objects.filter(user=user).update(last_seen_at=timezone.now() - timedelta(minutes=settings.IDLE_SESSION_MINUTES + 1))

    def test_boosted_get_keeps_the_destination(self):
        response = self.client.get("/universe/", HTTP_HX_REQUEST="true", HTTP_HX_BOOSTED="true")
        self.assertEqual(response.status_code, 200)
        self.assertIn("next=/universe/", response["HX-Redirect"])

    def test_plain_htmx_request_still_goes_to_plain_login(self):
        response = self.client.get("/universe/", HTTP_HX_REQUEST="true")
        self.assertEqual(response["HX-Redirect"], reverse("accounts:login"))
