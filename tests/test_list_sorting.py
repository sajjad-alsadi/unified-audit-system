from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class ListSortingTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        _login(self.client, self.head.username)

    def test_engagement_list_sorts_by_title(self):
        url = reverse("engagements:engagement_list") + "?sort=title&dir=desc"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_engagement_list_ignores_unknown_sort_field(self):
        url = reverse("engagements:engagement_list") + "?sort=evil;drop&dir=desc"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_plan_list_sorts_by_year(self):
        url = reverse("planning:plan_list") + "?sort=year&dir=asc"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_admin_users_sorts_by_name(self):
        make_user("admin_sort", "sysadmin")
        _login(self.client, "admin_sort")
        url = reverse("accounts:admin_users") + "?sort=name&dir=desc"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "aria-sort")

    def test_notification_list_sorts_by_created(self):
        url = reverse("notifications:list") + "?sort=created&dir=asc"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
