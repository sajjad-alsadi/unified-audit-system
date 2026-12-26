"""أهلية صلاحيات سجل البريد ونطاقه، وصفة المدير والمعاون (docs/specs/correspondence.md §5.2 و§10، PRD 9.2)."""
import re

from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone, translation

from apps.accounts.eligibility import eligible_roles, register_scope
from apps.accounts.forms import AccessRequestForm
from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import AccessRequest, HeadTitle, Permission, Role, RolePermission, User, UserPermission, users_with_permission_q
from apps.auditlog.models import AuditEvent
from tests.base import BaseUserTestCase, make_user
from tests.test_role_matrix import _login

ALL = {
    f"correspondence.{action}" for action in ("view", "register", "refer", "prepare", "review", "approve", "templates_manage")
}
MATRIX = {
    "head": ALL,
    "supervisor": ALL - {"correspondence.approve", "correspondence.templates_manage"},
    "auditor": {"correspondence.view", "correspondence.register", "correspondence.prepare"},
    "viewer": set(),
    "sysadmin": set(),
    "auditee": set(),
}
INELIGIBLE = ("viewer", "sysadmin", "auditee")


def _grant(user, code):
    """منح شخصي مباشر في القاعدة يتخطى طلب الوصول: يحاكي منحاً قديماً أو مدسوساً."""
    UserPermission.objects.create(user=user, permission=Permission.objects.get(code=code))
    return User.objects.get(pk=user.pk)


class RegisterEligibilityTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def test_matrix(self):
        self.assertEqual(set(Permission.objects.filter(code__startswith="correspondence.").values_list("code", flat=True)), ALL)
        for role, expected in MATRIX.items():
            with self.subTest(role=role):
                user = make_user(f"m_{role}", role)
                self.assertEqual({code for code in ALL if user.has_permission(code)}, expected)

    def test_eligible_roles(self):
        three = frozenset({"head", "supervisor", "auditor"})
        self.assertIsNone(eligible_roles("report.approve"))
        for action in ("view", "register", "refer", "prepare"):
            self.assertEqual(eligible_roles(f"correspondence.{action}"), three)
        self.assertEqual(eligible_roles("correspondence.review"), frozenset({"head", "supervisor"}))
        self.assertEqual(eligible_roles("correspondence.approve"), frozenset({"head"}))
        self.assertEqual(eligible_roles("correspondence.templates_manage"), frozenset({"head"}))

    def test_direct_grant_is_inert_for_ineligible(self):
        for role in INELIGIBLE:
            user = make_user(f"i_{role}", role)
            for code in ALL:
                with self.subTest(role=role, code=code):
                    user = _grant(user, code)
                    self.assertFalse(user.has_permission(code))
                    self.assertNotIn(code, user._permission_codes())
            self.assertIsNone(register_scope(user))

    def test_eligibility_costs_no_extra_query(self):
        user = User.objects.get(pk=make_user("aud", "auditor").pk)
        with self.assertNumQueries(1):
            user._permission_codes()

    def test_approve_grant_is_inert_for_supervisor(self):
        user = _grant(make_user("sup", "supervisor"), "correspondence.approve")
        self.assertFalse(user.has_permission("correspondence.approve"))

    def test_review_grant_is_inert_for_auditor(self):
        user = _grant(make_user("aud", "auditor"), "correspondence.review")
        self.assertFalse(user.has_permission("correspondence.review"))

    def test_register_scope_by_role(self):
        for role, expected in {"head": "all", "supervisor": "division", "auditor": "member"}.items():
            self.assertEqual(register_scope(make_user(f"s_{role}", role)), expected)

    def test_refer_grant_does_not_widen_auditor_scope(self):
        user = _grant(make_user("aud", "auditor"), "correspondence.refer")
        self.assertTrue(user.has_permission("correspondence.refer"))
        self.assertEqual(register_scope(user), "member")

    def test_scope_is_none_without_view_permission(self):
        Role.objects.get(code="auditor").role_permissions.filter(permission__code="correspondence.view").delete()
        self.assertIsNone(register_scope(make_user("aud", "auditor")))

    def test_superuser_without_eligible_role_is_denied(self):
        for role in INELIGIBLE:
            user = make_user(f"su_{role}", role, is_superuser=True)
            self.assertFalse(user.has_permission("correspondence.view"), role)
            self.assertIsNone(register_scope(user))
        self.assertTrue(user.has_permission("report.approve"), "الاستثناء خارج السجل كما كان")
        roleless = User.objects.create_user("su_none", "su_none@alsaqi.iq", "su", "x", is_superuser=True)
        self.assertFalse(roleless.has_permission("correspondence.view"))

    def test_users_with_permission_q_skips_ineligible(self):
        head, supervisor, viewer = make_user("h", "head"), make_user("s", "supervisor"), make_user("v", "viewer")
        for user in (supervisor, viewer):
            _grant(user, "correspondence.approve")
        found = User.objects.filter(users_with_permission_q("correspondence.approve")).distinct()
        self.assertEqual(list(found), [head])
        _grant(viewer, "report.approve")
        self.assertIn(viewer, User.objects.filter(users_with_permission_q("report.approve")))


class _AccessCase(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.requester = make_user("requester", "sysadmin")
        self.approver = make_user("approver", "sysadmin")
        self.admin = make_user("executor", "sysadmin")

    def _execute(self, request_type, username, **extra):
        row = AccessRequest.objects.create(
            request_type=request_type, target_username=username, requested_by=self.requester,
            approved_by=self.approver, approved_at=timezone.now(), status=AccessRequest.STATUS_APPROVED, **extra,
        )
        _login(self.client, "executor")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        return row


class GrantRequestEligibilityTests(_AccessCase):
    def _form(self, username, code):
        return AccessRequestForm({
            "request_type": "grant_permission", "target_username": username,
            "target_permission": Permission.objects.get(code=code).pk,
        })

    def test_grant_request_refused_for_ineligible_role(self):
        for role, code in (("viewer", "correspondence.view"), ("sysadmin", "correspondence.register"),
                           ("supervisor", "correspondence.approve"), ("auditor", "correspondence.review")):
            with self.subTest(role=role, code=code):
                user = make_user(f"g_{role}", role)
                form = self._form(user.username, code)
                self.assertFalse(form.is_valid())
                self.assertEqual(form.non_field_errors(), ["دور المستخدم المستهدف غير مؤهل لهذه الصلاحية؛ لا تُمنح له."])
                with translation.override("en"):
                    self.assertEqual(
                        self._form(user.username, code).non_field_errors(),
                        ["The target user's role is not eligible for this permission; it cannot be granted."],
                    )
                row = self._execute("grant_permission", user.username, target_permission=Permission.objects.get(code=code))
                self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
                self.assertFalse(UserPermission.objects.filter(user=user).exists())

    def test_eligible_grant_still_works(self):
        user = make_user("aud", "auditor")
        self.assertTrue(self._form("aud", "correspondence.refer").is_valid())
        row = self._execute("grant_permission", "aud", target_permission=Permission.objects.get(code="correspondence.refer"))
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        self.assertTrue(User.objects.get(pk=user.pk).has_permission("correspondence.refer"))


class InertGrantDisplayTests(_AccessCase):
    """صفحة الأدوار لا تعرض منحة لا تعمل كأنها فعّالة، وسببها من طبقة الأهلية نفسها."""

    TEXTS = {"ar": ("غير فعّالة", "الدور غير مؤهل لهذه الصلاحية"), "en": ("Inactive", "The role is not eligible for this permission")}

    def _row(self, language, *parts):
        """صف الجدول الذي يحوي كل الأجزاء، بلا وسوم."""
        with translation.override(language):
            content = self.client.get(reverse("accounts:admin_roles")).content.decode()
        rows = [row for row in re.findall(r"<tr>.*?</tr>", content, re.S) if all(part in row for part in parts)]
        self.assertEqual(len(rows), 1, parts)
        return rows[0]

    def test_direct_grant(self):
        viewer, auditor = make_user("inert_v", "viewer"), make_user("live_a", "auditor")
        roleless = User.objects.create_user("inert_none", "inert_none@example.com", "none", "x")
        for user in (viewer, auditor, roleless):
            _grant(user, "correspondence.refer")
        _grant(viewer, "report.approve")
        _login(self.client, "executor")
        for language, texts in self.TEXTS.items():
            for user, code, inert in (
                (viewer, "correspondence.refer", True),
                (roleless, "correspondence.refer", True),
                (auditor, "correspondence.refer", False),
                (viewer, "report.approve", False),
            ):
                with self.subTest(language=language, user=user.username, code=code):
                    self.assertEqual(User.objects.get(pk=user.pk).has_permission(code), not inert)
                    row = self._row(language, f"({user.username})", f"<code>{code}</code>")
                    for text in texts:
                        (self.assertIn if inert else self.assertNotIn)(text, row)
                    # عمود النص بعد الأول لا يلتفّ إلا بـcol-long؛ بلا ذلك يتراكب السبب على التاريخ والمنفّذ
                    self.assertRegex(row, rf'<td class="col-text col-long"[^>]*><div><code>{re.escape(code)}')

    def test_role_grant(self):
        code = "correspondence.approve"
        RolePermission.objects.create(role=Role.objects.get(code="viewer"), permission=Permission.objects.get(code=code))
        _login(self.client, "executor")
        for language, texts in self.TEXTS.items():
            with self.subTest(language=language):
                row = self._row(language, f"<code>{code}</code>")
                self.assertEqual(row.count("✓"), 1, "المدير وحده")
                for text in texts:
                    self.assertEqual(row.count(text), 1)
                self.assertNotIn(texts[0], self._row(language, "<code>correspondence.view</code>"))


class HeadTitleTests(_AccessCase):
    def _post(self, user, data):
        return self.client.post(reverse("accounts:admin_user_head_title", args=[user.pk]), data)

    def _events(self):
        return AuditEvent.objects.filter(event_code="user_head_title_changed")

    def test_title_is_set_and_audited(self):
        head = make_user("h", "head", head_title="")
        _login(self.client, "executor")
        self.assertRedirects(self._post(head, {"head_title": "deputy"}), reverse("accounts:admin_users"))
        head.refresh_from_db()
        self.assertEqual(head.head_title, HeadTitle.DEPUTY)
        event = self._events().get()
        self.assertEqual((event.username_snapshot, event.object_id), ("executor", str(head.pk)))
        self.assertEqual((event.detail["old_title"], event.detail["new_title"]), ("", "deputy"))

    def test_unchanged_title_is_not_audited(self):
        head = make_user("h", "head")
        _login(self.client, "executor")
        self._post(head, {"head_title": "director"})
        self.assertFalse(self._events().exists())

    def test_invalid_or_missing_title_is_refused(self):
        head = make_user("h", "head")
        _login(self.client, "executor")
        for data in ({"head_title": "chairman"}, {}):
            self._post(head, data)
            head.refresh_from_db()
            self.assertEqual(head.head_title, "director")
        self.assertFalse(self._events().exists())

    def test_title_can_be_unset(self):
        head = make_user("h", "head")
        _login(self.client, "executor")
        self._post(head, {"head_title": ""})
        head.refresh_from_db()
        self.assertEqual(head.head_title, "")
        self.assertEqual(self._events().get().detail["old_title"], "director")

    def test_title_refused_for_other_roles(self):
        _login(self.client, "executor")
        for role in ("supervisor", "auditor", "viewer", "sysadmin"):
            user = make_user(f"t_{role}", role)
            self._post(user, {"head_title": "director"})
            user.refresh_from_db()
            self.assertEqual(user.head_title, "", role)
            user.head_title = "director"
            with self.assertRaises(ValidationError):
                user.full_clean()
        self.assertFalse(self._events().exists())

    def test_title_requires_users_manage(self):
        head = make_user("h", "head", head_title="")
        for role in ("head", "supervisor", "auditor", "viewer"):
            actor = make_user(f"a_{role}", role)
            _login(self.client, actor.username)
            self.assertEqual(self._post(head, {"head_title": "director"}).status_code, 403, role)
        head.refresh_from_db()
        self.assertEqual(head.head_title, "")

    def test_title_is_post_only(self):
        head = make_user("h", "head")
        _login(self.client, "executor")
        self.assertEqual(self.client.get(reverse("accounts:admin_user_head_title", args=[head.pk])).status_code, 405)

    def test_role_change_clears_title(self):
        head = make_user("h", "head", head_title="deputy")
        row = self._execute("change_role", "h", target_role=Role.objects.get(code="supervisor"))
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        head.refresh_from_db()
        self.assertEqual((head.role.code, head.head_title), ("supervisor", ""))
        event = self._events().get()
        self.assertEqual((event.detail["old_title"], event.detail["new_title"]), ("deputy", ""))
        self.assertEqual(event.detail["access_request"], str(row.pk))

    def test_promotion_to_head_starts_unset_without_title_event(self):
        user = make_user("s", "supervisor")
        self._execute("change_role", "s", target_role=Role.objects.get(code="head"))
        user.refresh_from_db()
        self.assertEqual((user.role.code, user.head_title), ("head", ""))
        self.assertFalse(self._events().exists())

    def test_reactivation_keeps_role_and_title(self):
        head = make_user("h", "head", head_title="deputy", is_active=False)
        self._execute("reactivate_account", "h")
        head.refresh_from_db()
        self.assertEqual((head.is_active, head.role.code, head.head_title), (True, "head", "deputy"))

    def test_form_is_offered_for_heads_only_in_both_languages(self):
        head, auditor = make_user("h", "head", head_title="deputy"), make_user("a", "auditor")
        _login(self.client, "executor")
        for language, label in (("ar", "معاون المدير"), ("en", "Deputy Head of Department")):
            with self.subTest(language=language), translation.override(language):
                response = self.client.get(reverse("accounts:admin_users"))
                self.assertContains(response, reverse("accounts:admin_user_head_title", args=[head.pk]))
                self.assertNotContains(response, reverse("accounts:admin_user_head_title", args=[auditor.pk]))
                self.assertContains(response, f'<option value="deputy" selected>{label}</option>', html=True)


class HeadTitleMigrationTests(TransactionTestCase):
    def test_existing_heads_start_unset(self):
        before = [("accounts", "0012_user_permission")]
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        old_apps = executor.loader.project_state(before).apps
        role = old_apps.get_model("accounts", "Role").objects.create(code="head", name_ar="head", name_en="head")
        old = old_apps.get_model("accounts", "User").objects.create(
            username="legacy", email="legacy@alsaqi.iq", full_name="legacy", role=role)
        executor = MigrationExecutor(connection)
        executor.migrate([("accounts", "0013_user_head_title")])
        self.assertEqual(User.objects.get(pk=old.pk).head_title, HeadTitle.UNSET)
