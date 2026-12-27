import io
import uuid

import openpyxl
from django.urls import reverse
from django.utils import translation

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.auditlog.labels import EVENT_LABELS
from apps.auditlog.labels import event_label
from apps.auditlog.models import AuditEvent
from apps.universe.models import AuditableEntity

from tests.base import BaseUserTestCase
from tests.base import make_user
from tests.test_periodic_review import _login

LIST_AR = "/audit-log/"
LIST_EN = "/en/audit-log/"
EXPORT_HEADERS_AR = [
    "الطابع الزمني",
    "الحدث",
    "الفاعل",
    "IP",
    "نوع الكائن",
    "المعرّف",
    "النتيجة",
    "التفاصيل",
]


class AuditLogSetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.sysadmin = make_user("sysroot", "sysadmin")
        self.auditor = make_user("auditor1", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.entity = AuditableEntity.objects.create(
            name_ar="شعبة التسويات", entity_type="department"
        )
        self.auditee = make_user("client1", "auditee", entity=self.entity)
        self.success_event = self.make_event()
        self.failed_event = self.make_event(
            event_code="login_failed",
            username_snapshot="intruder",
            ip_address="10.0.0.9",
            object_type="",
            object_id="",
            result=AuditEvent.RESULT_FAILED,
            detail={},
        )

    def make_event(self, **overrides):
        params = dict(
            id=uuid.uuid4(),
            event_code="plan_item_created",
            username_snapshot="auditor1",
            ip_address="10.0.0.8",
            object_type="PlanItem",
            object_id="42",
            result=AuditEvent.RESULT_SUCCESS,
            detail={"sequence": 3, "quarter": "q2"},
        )
        params.update(overrides)
        return AuditEvent.objects.create(**params)


class AuditLogPermissionTests(AuditLogSetup):
    def test_allowed_roles_reach_list(self):
        for username in ["chief", "planner", "sysroot"]:
            _login(self.client, username)
            response = self.client.get(reverse("auditlog:list"))
            self.assertEqual(response.status_code, 200)

    def test_denied_roles_get_403_on_list(self):
        for username in ["auditor1", "watcher", "client1"]:
            _login(self.client, username)
            response = self.client.get(reverse("auditlog:list"))
            self.assertEqual(response.status_code, 403)

    def test_denied_roles_get_403_on_detail_and_export(self):
        _login(self.client, "auditor1")
        self.assertEqual(
            self.client.get(reverse("auditlog:detail", args=[self.success_event.pk])).status_code,
            403,
        )
        self.assertEqual(self.client.get(reverse("auditlog:export")).status_code, 403)


class AuditLogListTests(AuditLogSetup):
    def test_list_shows_events_with_labels(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("auditlog:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "إنشاء بند خطة")
        self.assertContains(response, "فشل تسجيل دخول")
        self.assertContains(response, "intruder")
        self.assertContains(response, "10.0.0.8")

    def test_list_english_route(self):
        _login(self.client, "chief")
        response = self.client.get(LIST_EN)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Plan item created")

    def test_filter_by_event_code(self):
        _login(self.client, "chief")
        response = self.client.get(LIST_AR, {"event_code": "login_failed"})
        self.assertContains(response, "فشل تسجيل دخول")
        self.assertNotContains(response, "إنشاء بند خطة")

    def test_filter_by_username_result_and_dates(self):
        _login(self.client, "chief")
        response = self.client.get(LIST_AR, {"username": "auditor1"})
        self.assertContains(response, "auditor1")
        self.assertNotContains(response, "intruder")
        response = self.client.get(LIST_AR, {"result": AuditEvent.RESULT_FAILED})
        self.assertContains(response, "intruder")
        self.assertNotContains(response, "auditor1")
        response = self.client.get(
            LIST_AR, {"from": "2100-01-01"}
        )
        self.assertContains(response, "لا أحداث ضمن هذه التصفية.")
        response = self.client.get(
            LIST_AR, {"to": "2100-01-01", "from": "1999-01-01"}
        )
        self.assertContains(response, "auditor1")

    def test_filter_by_object_type(self):
        _login(self.client, "chief")
        response = self.client.get(LIST_AR, {"object_type": "PlanItem"})
        self.assertContains(response, "PlanItem")
        self.assertNotContains(response, "intruder")

    def test_pagination_fifty_per_page(self):
        for index in range(55):
            self.make_event(
                event_code=f"custom_event_{index}",
                username_snapshot=f"user{index}",
            )
        _login(self.client, "chief")
        response = self.client.get(LIST_AR)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["page_obj"].object_list), 50)
        self.assertEqual(response.context["page_obj"].paginator.num_pages, 2)
        response = self.client.get(LIST_AR, {"page": 2})
        self.assertEqual(response.status_code, 200)

    def test_real_recorded_events_appear(self):
        _login(self.client, "chief")
        response = self.client.get(LIST_AR)
        self.assertContains(response, "تسجيل دخول ناجح")


class AuditLogDetailTests(AuditLogSetup):
    def test_detail_shows_fields_and_json_items(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("auditlog:detail", args=[self.success_event.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "تفاصيل حدث التدقيق")
        self.assertContains(response, "إنشاء بند خطة")
        self.assertContains(response, "sequence")
        self.assertContains(response, "q2")

    def test_detail_without_extra_details(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("auditlog:detail", args=[self.failed_event.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "لا تفاصيل إضافية لهذا الحدث.")


class AuditLogExportTests(AuditLogSetup):
    def export(self, query=""):
        _login(self.client, "chief")
        response = self.client.get(f"/audit-log/export/{query}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        workbook = openpyxl.load_workbook(io.BytesIO(b"".join(response.streaming_content)))
        return workbook.active

    def test_export_content(self):
        sheet = self.export()
        self.assertEqual([cell.value for cell in sheet[1]], EXPORT_HEADERS_AR)
        values = [row[1].value for row in sheet.iter_rows(min_row=2)]
        self.assertIn(str(event_label("plan_item_created")), values)
        self.assertIn(str(event_label("login_failed")), values)
        detail_row = next(
            row for row in sheet.iter_rows(min_row=2) if row[1].value == str(event_label("plan_item_created"))
        )
        self.assertIn("sequence", detail_row[7].value)
        self.assertEqual(detail_row[6].value, "نجاح")

    def test_export_respects_filters(self):
        sheet = self.export("?event_code=login_failed")
        values = [row[1].value for row in sheet.iter_rows(min_row=2)]
        self.assertIn(str(event_label("login_failed")), values)
        self.assertNotIn(str(event_label("plan_item_created")), values)

    def test_export_permission(self):
        _login(self.client, "watcher")
        response = self.client.get(reverse("auditlog:export"))
        self.assertEqual(response.status_code, 403)


class AuditLogReadOnlyTests(AuditLogSetup):
    def test_views_do_not_write_to_log(self):
        _login(self.client, "chief")
        before = AuditEvent.objects.count()
        self.client.get(reverse("auditlog:list"))
        self.client.get(reverse("auditlog:detail", args=[self.success_event.pk]))
        self.assertEqual(AuditEvent.objects.count(), before, "القراءة الصفحية لا تكتب في السجل")
        # التصدير ملف يخرج من النظام فيُسجَّل حدثاً واحداً (S3)، ولا شيء غيره
        self.client.get(reverse("auditlog:export"))
        self.assertEqual(AuditEvent.objects.count(), before + 1)
        self.assertEqual(AuditEvent.objects.latest("created_at").event_code, "log_exported")

    def test_labels_fallback_to_raw_code(self):
        with translation.override("ar"):
            self.assertEqual(str(EVENT_LABELS["report_issue_blocked"]), "إيقاف إصدار تقرير أو تصحيحه لخلل في محتواه")
        with translation.override("en"):
            self.assertEqual(str(EVENT_LABELS["report_issue_blocked"]), "Report issue or correction blocked: problem with its content")
        self.assertEqual(len(EVENT_LABELS), 218)  # +1 register_exported (سجل البريد §13)، +3 report_correction_submitted/rejected/withdrawn (docs/specs/reporting.md §2.8)، +1 entry_commission_linked (سجل البريد §8.3)، +1 outgoing_reply_set (سجل البريد §8.2)، +1 incoming_referred (سجل البريد §8.2)، +1 letter_gap_dismissed (سجل البريد §6.4)، +2 معاينة الكتاب المحرَّر وتوليد ملفه (سجل البريد §5 و§7)، +5 قوالب الكتب (سجل البريد §7.4)، +1 report_details_updated (docs/specs/reporting.md §2.7)، +2 entry_report_issued/entry_report_corrected (سجل البريد §12.1)، +1 entry_rearchived (سجل البريد §4.1)، +9 دورة الصادر (سجل البريد §5)، +9 تسجيل الوارد وإجراءاته ومعاينة ملفاته وتنزيلها (سجل البريد §8.1 و§9)، +2 correspondence_file_uploaded/withdrawn (سجل البريد §9)، +1 register_opening_set (سجل البريد §4)، +1 user_head_title_changed (سجل البريد §5.2)، +1 finding_severity_corrected (PRD 4.2.2)، +1 rcm_version_returned_to_draft، +4 report_reviewed/report_issue_blocked/report_version_integrity_failed/distribution_password_viewed (ن-11، م-36–م-38)، +1 password_change_enforced (م-10)، +2 first_admin_created/role_permissions_seeded (ن-03)، +2 finding_closed/rcm_content_added (ع-14، ع-04)، +13 للسلف وتصدير السجل، + 38 تسمية (tasks/plan-audit-event-labels.md) بعد 90، و15 أخرى عبر _record (ملاحظة Codex)، +2 evidence_previewed/response_attachment_previewed
        self.assertEqual(event_label("brand_new_event"), "brand_new_event")
