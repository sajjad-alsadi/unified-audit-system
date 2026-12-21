from collections import namedtuple
from decimal import Decimal
from unittest import mock

from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.notifications.models import Event, Notification, StorageCapacityState
from apps.notifications.scan import run_scan, scan_storage_capacity

from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now

DISK = namedtuple("DiskUsage", ["total", "used", "free"])


def disk_usage_for(percent):
    total = 1_000_000_000
    used = int(total * percent / 100)
    return DISK(total=total, used=used, free=total - used)


class StorageCapacitySetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.sysadmin = make_user("sysroot", "sysadmin")
        self.head = make_user("chief", "head")
        self.auditor = make_user("auditor1", "auditor")

    def run_check(self, percent):
        with mock.patch("apps.notifications.scan._disk_usage", return_value=disk_usage_for(percent)):
            return scan_storage_capacity()

    def state(self):
        return StorageCapacityState.objects.get(component="media")

    def notifications_for(self, user, event=None):
        qs = Notification.objects.filter(recipient=user, is_deleted=False)
        if event:
            qs = qs.filter(event_code=event)
        return list(qs)

    def _login(self, user):
        self.client.logout()
        self.client.post(
            reverse("accounts:login"), {"username": user.username, "password": TEST_PASSWORD}
        )
        if not user.mfa_enabled:
            enable_mfa(user)
            user.refresh_from_db()
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class StorageCapacityTests(StorageCapacitySetup):
    def test_below_threshold_creates_no_notification_and_records_ok_state(self):
        created = self.run_check(60)
        self.assertEqual(created, [])
        state = self.state()
        self.assertEqual(state.last_status, StorageCapacityState.Status.OK)
        self.assertEqual(state.last_alert_level, "none")
        self.assertEqual(state.last_percent, Decimal("60.00"))
        self.assertEqual(state.last_used_bytes, 600_000_000)
        self.assertEqual(state.last_total_bytes, 1_000_000_000)
        self.assertIsNotNone(state.last_checked_at)
        self.assertIsNotNone(state.last_success_at)

    def test_exactly_70_fires_warning_once(self):
        created = self.run_check(70)
        self.assertEqual([n.event_code for n in created], [Event.STORAGE_CAPACITY_WARNING])
        self.assertEqual(self.state().last_alert_level, "70")
        self.assertEqual(self.notifications_for(self.sysadmin, Event.STORAGE_CAPACITY_WARNING), created)
        self.assertEqual(self.notifications_for(self.head, Event.STORAGE_CAPACITY_WARNING), [])

    def test_above_70_first_run_fires_warning(self):
        created = self.run_check(75)
        self.assertEqual([n.event_code for n in created], [Event.STORAGE_CAPACITY_WARNING])
        self.assertEqual(self.state().last_alert_level, "70")

    def test_exactly_85_fires_critical(self):
        created = self.run_check(85)
        self.assertEqual([n.event_code for n in created], [Event.STORAGE_CAPACITY_CRITICAL])
        self.assertEqual(self.state().last_alert_level, "85")

    def test_escalation_from_70_to_85_fires_critical_only(self):
        self.run_check(72)
        created = self.run_check(86)
        self.assertEqual([n.event_code for n in created], [Event.STORAGE_CAPACITY_CRITICAL])
        self.assertEqual(self.state().last_alert_level, "85")
        self.assertEqual(len(self.notifications_for(self.sysadmin, Event.STORAGE_CAPACITY_WARNING)), 1)

    def test_repeated_runs_do_not_duplicate_notifications(self):
        self.run_check(90)
        created = self.run_check(90)
        self.assertEqual(created, [])
        self.assertEqual(len(self.notifications_for(self.sysadmin, Event.STORAGE_CAPACITY_CRITICAL)), 1)

    def test_recovery_below_80_rearms_critical_then_new_crossing_refires(self):
        self.run_check(86)
        self.assertEqual(self.state().last_alert_level, "85")
        created = self.run_check(79)
        self.assertEqual(created, [])
        self.assertEqual(self.state().last_alert_level, "70")
        created = self.run_check(86)
        self.assertEqual([n.event_code for n in created], [Event.STORAGE_CAPACITY_CRITICAL])

    def test_recovery_within_80_keeps_critical_level(self):
        self.run_check(86)
        created = self.run_check(81)
        self.assertEqual(created, [])
        self.assertEqual(self.state().last_alert_level, "85")

    def test_recovery_below_65_rearms_warning_then_new_crossing_refires(self):
        self.run_check(72)
        created = self.run_check(64)
        self.assertEqual(created, [])
        self.assertEqual(self.state().last_alert_level, "none")
        created = self.run_check(71)
        self.assertEqual([n.event_code for n in created], [Event.STORAGE_CAPACITY_WARNING])

    def test_recovery_within_65_keeps_warning_level(self):
        self.run_check(72)
        created = self.run_check(66)
        self.assertEqual(created, [])
        self.assertEqual(self.state().last_alert_level, "70")

    def test_read_failure_records_failed_state_without_misleading_values(self):
        self.run_check(50)
        with mock.patch(
            "apps.notifications.scan._disk_usage", side_effect=OSError("permission denied")
        ):
            created = scan_storage_capacity()
        self.assertEqual([n.event_code for n in created], [Event.STORAGE_CAPACITY_CHECK_FAILED])
        state = self.state()
        self.assertEqual(state.last_status, StorageCapacityState.Status.FAILED)
        self.assertIsNone(state.last_percent)
        self.assertIsNone(state.last_used_bytes)
        self.assertIsNone(state.last_total_bytes)
        self.assertIn("permission denied", state.last_error)
        self.assertEqual(state.last_alert_level, "none")
        self.assertEqual(len(self.notifications_for(self.sysadmin, Event.STORAGE_CAPACITY_CHECK_FAILED)), 1)
        self.assertEqual(self.notifications_for(self.head, Event.STORAGE_CAPACITY_CHECK_FAILED), [])

    def test_repeated_read_failures_do_not_duplicate_notifications(self):
        with mock.patch("apps.notifications.scan._disk_usage", side_effect=OSError("down")):
            scan_storage_capacity()
            created = scan_storage_capacity()
        self.assertEqual(created, [])

    def test_recovery_from_failure_then_next_failure_notifies_again(self):
        self.run_check(50)
        with mock.patch("apps.notifications.scan._disk_usage", side_effect=OSError("down")):
            scan_storage_capacity()
        created = self.run_check(50)
        self.assertEqual(created, [])
        self.assertEqual(self.state().last_status, StorageCapacityState.Status.OK)
        with mock.patch("apps.notifications.scan._disk_usage", side_effect=OSError("down again")):
            created = scan_storage_capacity()
        self.assertEqual([n.event_code for n in created], [Event.STORAGE_CAPACITY_CHECK_FAILED])

    def test_run_scan_includes_storage_check(self):
        with mock.patch(
            "apps.notifications.scan._disk_usage", return_value=disk_usage_for(91)
        ):
            created, _retried = run_scan()
        self.assertIn(Event.STORAGE_CAPACITY_CRITICAL, [n.event_code for n in created])

    def test_periodic_command_includes_storage_check(self):
        with mock.patch(
            "apps.notifications.scan._disk_usage", return_value=disk_usage_for(72)
        ):
            call_command("notifications_scan")
        self.assertEqual(
            len(self.notifications_for(self.sysadmin, Event.STORAGE_CAPACITY_WARNING)), 1
        )


class StorageCapacityBannerTests(StorageCapacitySetup):
    def test_banner_visible_for_sysadmin_with_last_check_values(self):
        self.run_check(73)
        self._login(self.sysadmin)
        response = self.client.get(reverse("notifications:list"))
        self.assertContains(response, "73.0%")
        self.assertContains(response, "0.7")
        self.assertContains(response, "1.0 GB")

    def test_banner_hidden_for_other_roles(self):
        self.run_check(73)
        self._login(self.head)
        response = self.client.get(reverse("notifications:list"))
        self.assertNotContains(response, "73.0%")

    def test_banner_shows_failure_state_without_values(self):
        self.run_check(50)
        with mock.patch("apps.notifications.scan._disk_usage", side_effect=OSError("down")):
            scan_storage_capacity()
        self._login(self.sysadmin)
        response = self.client.get(reverse("notifications:list"))
        self.assertNotContains(response, "50.0%")
        self.assertNotContains(response, "0.5 / ")


class StorageCapacityI18nTests(StorageCapacitySetup):
    def test_event_titles_translate_in_ar_and_en(self):
        from django.utils import translation

        for code in (
            Event.STORAGE_CAPACITY_WARNING,
            Event.STORAGE_CAPACITY_CRITICAL,
            Event.STORAGE_CAPACITY_CHECK_FAILED,
        ):
            with translation.override("ar"):
                ar_title = str(code.label)
            with translation.override("en"):
                en_title = str(code.label)
            self.assertTrue(ar_title)
            self.assertTrue(en_title)
            self.assertNotEqual(ar_title, en_title)

    def test_banner_renders_in_english(self):
        from django.utils import translation

        self.run_check(73)
        self._login(self.sysadmin)
        with translation.override("en"):
            response = self.client.get(reverse("notifications:list"))
        self.assertContains(response, "storage capacity check")
        self.assertContains(response, "73.0")
