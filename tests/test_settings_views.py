from datetime import date

from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.auditlog.models import AuditEvent
from apps.settings_i18n.forms import OfficialHolidayForm
from apps.settings_i18n.models import OfficialHoliday
from apps.settings_i18n.models import SystemSettings
from apps.settings_i18n.models import WORKING_WEEKDAYS

from tests.base import BaseUserTestCase
from tests.base import make_user
from tests.test_periodic_review import _login

SETTINGS_AR = "/settings/"
SETTINGS_EN = "/en/settings/"


class SettingsSetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.sysadmin = make_user("sysroot", "sysadmin")
        self.auditor = make_user("auditor1", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.auditee = make_user("client1", "auditee")


class SettingsPermissionTests(SettingsSetup):
    def test_holiday_editor_invalid_submission_and_permission(self):
        path = reverse("app_settings:holiday_create")
        _login(self.client, "sysroot")
        response = self.client.post(path, {"year": "2030"}, HTTP_X_UAS_EDITOR="1")
        self.assertContains(response, "data-editor-content")
        self.assertContains(response, 'value="2030"')
        self.assertTrue(response.context["holiday_form"].errors)
        _login(self.client, "chief")
        self.assertEqual(self.client.post(path, HTTP_X_UAS_EDITOR="1").status_code, 403)

    def test_sysadmin_reaches_settings_head_denied(self):
        _login(self.client, "sysroot")
        self.assertEqual(self.client.get(SETTINGS_AR).status_code, 200)
        _login(self.client, "chief")
        self.assertEqual(self.client.get(SETTINGS_AR).status_code, 403)

    def test_denied_roles_get_403(self):
        for username in ["planner", "auditor1", "watcher", "client1"]:
            _login(self.client, username)
            response = self.client.get(SETTINGS_AR)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(self.client.post(SETTINGS_AR, {"company_name": "x"}).status_code, 403)

    def test_settings_link_visible_for_sysadmin_only(self):
        _login(self.client, "sysroot")
        self.assertContains(self.client.get(SETTINGS_AR), 'href="/settings/"')
        _login(self.client, "watcher")
        response = self.client.get(reverse("core:dashboard"))
        self.assertNotContains(response, 'href="/settings/"')


class SystemSettingsTests(SettingsSetup):
    def test_first_visit_creates_default_settings(self):
        _login(self.client, "sysroot")
        response = self.client.get(SETTINGS_AR)
        self.assertEqual(response.status_code, 200)
        obj = SystemSettings.load()
        self.assertEqual(obj.company_name, "شركة الساقي لخدمات الدفع الإلكتروني")
        self.assertEqual(obj.division_name, "قسم الرقابة والتدقيق الداخلي")
        self.assertEqual(obj.report_footer_text, "محدود التداول")
        self.assertEqual(SystemSettings.objects.count(), 1)

    def test_load_is_singleton(self):
        first = SystemSettings.load()
        second = SystemSettings.load()
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(SystemSettings.objects.count(), 1)

    def test_update_settings_records_event(self):
        _login(self.client, "sysroot")
        response = self.client.post(
            SETTINGS_AR,
            {
                "company_name": "شركة الساقي لخدمات الدفع الإلكتروني",
                "division_name": "قسم الرقابة",
                "report_footer_text": "سري",
            },
        )
        self.assertEqual(response.status_code, 302)
        obj = SystemSettings.load()
        self.assertEqual(obj.division_name, "قسم الرقابة")
        self.assertEqual(obj.report_footer_text, "سري")
        self.assertEqual(obj.updated_by.username, "sysroot")
        self.assertTrue(AuditEvent.objects.filter(event_code="settings_updated").exists())

    def test_blank_settings_rejected(self):
        _login(self.client, "sysroot")
        response = self.client.post(SETTINGS_AR, {"company_name": "", "division_name": ""})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "يرجى تصحيح الأخطاء أدناه.")
        self.assertFalse(AuditEvent.objects.filter(event_code="settings_updated").exists())

    def test_both_language_routes(self):
        _login(self.client, "sysroot")
        self.assertEqual(self.client.get(SETTINGS_AR).status_code, 200)
        self.assertEqual(self.client.get(SETTINGS_EN).status_code, 200)


class OfficialHolidayTests(SettingsSetup):
    def test_create_holiday_records_event_and_redirects(self):
        _login(self.client, "sysroot")
        response = self.client.post(
            reverse("app_settings:holiday_create"),
            {"date": "2026-01-01", "name_ar": "رأس السنة", "year": "2026"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(OfficialHoliday.objects.filter(date=date(2026, 1, 1)).exists())
        event = AuditEvent.objects.get(event_code="holiday_created")
        self.assertEqual(event.detail["date"], "2026-01-01")
        self.assertEqual(event.detail["name"], "رأس السنة")

    def test_duplicate_date_rejected(self):
        OfficialHoliday.objects.create(date=date(2026, 1, 1), name_ar="رأس السنة")
        form = OfficialHolidayForm({"date": "2026-01-01", "name_ar": "عطلة أخرى"})
        self.assertFalse(form.is_valid())
        self.assertEqual(
            form.errors["date"],
            ["يوجد عطلة رسمية مسجلة في هذا التاريخ."],
        )

    def test_duplicate_date_via_view_shows_error_message(self):
        _login(self.client, "sysroot")
        self.client.post(
            reverse("app_settings:holiday_create"),
            {"date": "2026-01-01", "name_ar": "رأس السنة", "year": "2026"},
        )
        response = self.client.post(
            reverse("app_settings:holiday_create"),
            {"date": "2026-01-01", "name_ar": "عطلة أخرى", "year": "2026"},
            follow=True,
        )
        self.assertContains(response, "تعذر حفظ العطلة الرسمية.")
        self.assertEqual(OfficialHoliday.objects.filter(date=date(2026, 1, 1)).count(), 1)
        self.assertEqual(AuditEvent.objects.filter(event_code="holiday_created").count(), 1)

    def test_holiday_create_get_not_allowed(self):
        _login(self.client, "sysroot")
        self.assertEqual(self.client.get(reverse("app_settings:holiday_create")).status_code, 405)

    def test_delete_holiday_records_event(self):
        holiday = OfficialHoliday.objects.create(date=date(2026, 1, 1), name_ar="رأس السنة")
        _login(self.client, "sysroot")
        response = self.client.post(reverse("app_settings:holiday_delete", args=[holiday.pk]), {"year": "2026"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(OfficialHoliday.objects.count(), 0)
        event = AuditEvent.objects.get(event_code="holiday_deleted")
        self.assertEqual(event.detail["date"], "2026-01-01")

    def test_year_filter(self):
        OfficialHoliday.objects.create(date=date(2025, 1, 1), name_ar="عطلة 2025")
        OfficialHoliday.objects.create(date=date(2026, 3, 21), name_ar="عيد الأم")
        _login(self.client, "sysroot")
        response = self.client.get(SETTINGS_AR, {"year": "2025"})
        self.assertContains(response, "عطلة 2025")
        self.assertNotContains(response, "عيد الأم")

    def test_holiday_table_lists_holidays(self):
        OfficialHoliday.objects.create(date=date(2026, 1, 1), name_ar="رأس السنة")
        _login(self.client, "sysroot")
        response = self.client.get(SETTINGS_AR, {"year": "2026"})
        self.assertContains(response, "رأس السنة")

    def test_working_weekdays_card_displayed(self):
        _login(self.client, "sysroot")
        response = self.client.get(SETTINGS_AR)
        self.assertContains(response, "أيام العمل الأسبوعية")
        labels = [str(label) for _, label in WORKING_WEEKDAYS]
        for label in labels:
            self.assertContains(response, label)
