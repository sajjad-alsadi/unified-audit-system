"""حماية سجل البريد ورقم التقرير ومُعدّيه في PostgreSQL نفسها، وتزامنه (docs/specs/correspondence.md §4 و§5.1 و§9 و§14، والمعايير 2 و12 و17).

كل رفض هنا بـSQL مباشر يتجاوز النموذج، وكل مسموح به ينفّذه التطبيق فعلاً.
"""
import importlib
import os
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from datetime import date, timedelta
from threading import Event
from types import SimpleNamespace
from unittest import mock, skipUnless

from django.apps import apps as django_apps
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import DatabaseError, ProgrammingError, connection, models, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.http import Http404
from django.test import RequestFactory, SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone

from apps.accounts.models import Division, User
from apps.accounts.views import admin_user_head_title
from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record
from apps.correspondence import commissions, entries, incoming, numbering, outgoing, referrals, template_versions
from apps.correspondence.engagement_letters import create_start_draft
from apps.correspondence.gaps import dismiss_gap, missing_letters
from apps.correspondence.models import (
    FROZEN_FIELDS,
    FROZEN_INCOMING_FIELDS,
    FROZEN_OUTGOING_FIELDS,
    NUMBERED_TRANSITIONS,
    Direction,
    Entry,
    EntryFile,
    FileRole,
    FileWithdrawal,
    GapDismissal,
    Kind,
    LetterTemplate,
    Purpose,
    Referral,
    RegisterCounter,
    Status,
    TemplateEditor,
    TemplateKey,
    TemplateStatus,
    TemplateVersion,
)
from apps.correspondence.numbering import grant_number, set_opening_number
from apps.engagements.models import Engagement, EngagementStatus, next_sequence
from apps.notifications.models import Notification
from apps.notifications.scan import scan_correspondence_due
from apps.reports.models import PeriodicReport, ReportPreparer, ReportState
from apps.universe.models import AuditableEntity
from tests.base import make_user, open_register, race, seed_letter_templates, wait_until_blocked
from tests.test_correspondence_archive import DECEMBER, JANUARY, MIDNIGHT
from tests.test_correspondence_composed import PDF, RENDER
from tests.test_correspondence_files import note, upload
from tests.test_correspondence_incoming import IncomingTestCase
from tests.test_correspondence_outgoing import IP, letter_data, other_pdf, seen_now
from tests.test_correspondence_referrals import ReferralMixin
from tests.test_correspondence_reports import ReportTestCase

OUT, IN = Direction.OUTGOING, Direction.INCOMING
ENTRY, FILE, WITHDRAWAL = "correspondence_entry", "correspondence_entryfile", "correspondence_filewithdrawal"
COUNTER, REPORT, PREPARER = "correspondence_registercounter", "reports_periodicreport", "reports_reportpreparer"
CORRECTION = "reports_reportcorrection"
VERSION, EDITOR = "correspondence_templateversion", "correspondence_templateeditor"
DISMISSAL = "correspondence_gapdismissal"
REFERRAL = "correspondence_referral"

entry_migration = importlib.import_module("apps.correspondence.migrations.0003_register_protection")
end_letter_migration = importlib.import_module("apps.correspondence.migrations.0010_end_letters")
commission_migration = importlib.import_module("apps.correspondence.migrations.0009_commissions")
reply_migration = importlib.import_module("apps.correspondence.migrations.0008_replies")
referral_migration = importlib.import_module("apps.correspondence.migrations.0007_referrals")
gap_migration = importlib.import_module("apps.correspondence.migrations.0006_letter_gaps")
composed_migration = importlib.import_module("apps.correspondence.migrations.0005_composed_letters")
template_migration = importlib.import_module("apps.correspondence.migrations.0004_letter_templates")
report_migration = importlib.import_module("apps.reports.migrations.0009_official_reference_trigger")
preparer_migration = importlib.import_module("apps.reports.migrations.0013_report_preparers_protection")
correction_migration = importlib.import_module("apps.reports.migrations.0015_report_corrections")
on_postgres = skipUnless(connection.vendor == "postgresql", "المحفِّزات والأقفال في PostgreSQL وحدها")


FIXED_ENGAGEMENT = ("report", "start", "end", "cancellation")


class MigrationTests(SimpleTestCase):
    def test_trigger_freezes_exactly_what_the_model_freezes(self):
        self.assertEqual(end_letter_migration.FROZEN, FROZEN_FIELDS)
        self.assertEqual(end_letter_migration.FROZEN_OUTGOING, FROZEN_OUTGOING_FIELDS)
        self.assertEqual(entry_migration.FROZEN_INCOMING, FROZEN_INCOMING_FIELDS)
        self.assertEqual(
            referral_migration.TRANSITIONS,
            {old.value: tuple(new.value for new in allowed) for old, allowed in NUMBERED_TRANSITIONS.items()},
        )

    def test_template_trigger_covers_every_column_but_the_status(self):
        columns = [field.column for field in TemplateVersion._meta.concrete_fields if field.column != "status"]
        self.assertCountEqual(template_migration.FROZEN, columns)

    def test_nothing_runs_off_postgresql_even_in_production(self):
        editor = SimpleNamespace(connection=SimpleNamespace(vendor="sqlite"), execute=self.fail)
        with mock.patch.dict(os.environ, {"DEBUG": "0", "POSTGRES_APP_USER": ""}):
            for step in (
                entry_migration.create_triggers,
                entry_migration.drop_triggers,
                entry_migration.restrict_app_role,
                composed_migration.freeze_new_fields,
                composed_migration.restore_previous_function,
                template_migration.create_trigger,
                template_migration.drop_trigger,
                template_migration.restrict_app_role,
                gap_migration.create_trigger,
                gap_migration.drop_trigger,
                gap_migration.restrict_app_role,
                referral_migration.create_triggers,
                referral_migration.drop_triggers,
                referral_migration.restrict_app_role,
                reply_migration.protect_replies,
                reply_migration.restore_previous_functions,
                commission_migration.protect_commissions,
                commission_migration.restore_previous_functions,
                end_letter_migration.protect_end_letters,
                end_letter_migration.restore_previous_functions,
                report_migration.create_trigger,
                report_migration.drop_trigger,
                report_migration.restrict_app_role,
                preparer_migration.create_trigger,
                preparer_migration.drop_trigger,
                preparer_migration.restrict_app_role,
                correction_migration.create_trigger,
                correction_migration.drop_trigger,
                correction_migration.restrict_app_role,
            ):
                step(None, editor)


class SqlTestCase(ReferralMixin, ReportTestCase):
    def sql(self, statement, *params):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(statement, params)
            return cursor.rowcount

    def write(self, row, **values):
        """تعديل مباشر في الجدول لصف واحد."""
        columns = ", ".join(f"{column} = %s" for column in values)
        changed = self.sql(f"UPDATE {row._meta.db_table} SET {columns} WHERE id = %s", *values.values(), row.pk)
        self.assertEqual(changed, 1)

    def assertBlocked(self, message, action, *args, **kwargs):
        with self.assertRaisesRegex(DatabaseError, message):
            action(*args, **kwargs)

    def other(self, row, column):
        """قيمة صالحة النوع تختلف عن الحالية."""
        field, current = row._meta.get_field(column), getattr(row, column)
        if field.is_relation:
            if field.related_model is TemplateVersion:
                return TemplateVersion.objects.exclude(pk=current).first().pk
            if field.related_model is Entry:
                return self.other_entry.pk
            related = {"User": self.auditee, "Engagement": self.other_engagement, "PeriodicReport": self.other_report}
            return related.get(field.related_model.__name__, self.entity).pk
        if isinstance(field, models.DateTimeField):
            return DECEMBER + timedelta(days=400)
        if isinstance(field, models.DateField):
            return date(2020, 1, 1)
        if isinstance(field, models.BooleanField):
            return not current
        if isinstance(field, models.IntegerField):
            return (current or 0) + 7
        return uuid.uuid4() if isinstance(field, models.UUIDField) else "zz"


@on_postgres
class EntryTriggerTests(SqlTestCase):
    def setUp(self):
        super().setUp()
        self.other_engagement = self.make_engagement(Division.CONTROL)
        self.other_report = self.make_report(ReportState.DRAFT)
        self.other_entry = self.outgoing()

    def composed(self, number, **fields):
        """كتاب محرَّر مرقّم يُدرج مباشرة: ما يُختبر هنا هو القاعدة لا الخدمة."""
        return self.outgoing(
            engagement=self.engagement, body="نص", template_version=TemplateVersion.objects.first(),
            status=Status.APPROVED, year=2026, number=number, dated_on=DECEMBER.date(), **fields,
        )

    def numbered(self):
        letter = self.reviewed()
        start, report = self.composed(901, kind=Kind.START), self.issued_report()
        Entry.objects.filter(kind=Kind.END).update(is_deleted=True)  # مسودة النظام؛ والمختبَر هنا مرقّم
        return {
            "start": start,
            "end": self.composed(904, kind=Kind.END, refers_to=start, about_report=report),
            "manual end": self.manual_end(),
            "cancellation": self.composed(902, kind=Kind.GENERAL, purpose=Purpose.CANCELLATION, refers_to=start),
            "general": self.composed(903, kind=Kind.GENERAL),
            "letter": self.approve(letter),
            "report": self.entry_of(report),
            "incoming": self.register(actor=self.director, engagement=self.engagement),
        }

    def manual_end(self):
        engagement = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)
        return self.outgoing(
            engagement=engagement, body="نص", template_version=TemplateVersion.objects.first(), status=Status.APPROVED, year=2026,
            number=905, dated_on=DECEMBER.date(), kind=Kind.END, about_report=self.make_report(ReportState.ISSUED, engagement=engagement),
            manual_reference="77", manual_reference_on=date(2025, 1, 5),
        )

    def test_raw_sql_cannot_change_a_frozen_column_or_delete(self):
        for name, entry in self.numbered().items():
            entry = self.fresh(entry)
            own = FROZEN_OUTGOING_FIELDS if entry.direction == OUT else FROZEN_INCOMING_FIELDS
            frozen = [*FROZEN_FIELDS, *own, *(["engagement_id"] if name.removeprefix("manual ") in FIXED_ENGAGEMENT else [])]
            before = Entry.objects.filter(pk=entry.pk).values().get()
            for column in frozen:
                values = [self.other(entry, column)]
                if getattr(entry, column) is not None and Entry._meta.get_field(column).null:
                    values.append(None)
                for value in values:
                    with self.subTest(entry=name, column=column, value=value):
                        self.assertBlocked("numbered entry", self.write, entry, **{column: value})
            with self.subTest(entry=name, action="delete"):
                self.assertBlocked("DELETE blocked", self.sql, f"DELETE FROM {ENTRY} WHERE id = %s", entry.pk)
            with self.subTest(entry=name, action="is_deleted"), self.assertRaises(DatabaseError):
                self.write(entry, is_deleted=True)
            self.assertEqual(Entry.objects.filter(pk=entry.pk).values().get(), before)

    def test_every_other_column_stays_writable(self):
        for name, entry in self.numbered().items():
            entry = self.fresh(entry)
            own = FROZEN_OUTGOING_FIELDS if entry.direction == OUT else FROZEN_INCOMING_FIELDS
            fixed = {*FROZEN_FIELDS, *own, "status", "is_deleted", "current_referral_id", "closed_by_reply_id", "is_commission", *(["engagement_id"] if name.removeprefix("manual ") in FIXED_ENGAGEMENT else [])}
            for column in [field.attname for field in Entry._meta.concrete_fields if field.attname not in fixed]:
                with self.subTest(entry=name, column=column):
                    self.write(entry, **{column: self.other(entry, column)})

    def test_status_moves_only_along_the_register_paths(self):
        paths = {
            "registered": {"closed"},  # و«محال» يستلزم إحالة: ReferralTriggerTests
            "closed": {"registered"},
            "approved": {"issued", "cancelled"},
            "issued": set(),
            "cancelled": set(),
        }
        made = self.one_of_each()
        for old, allowed in paths.items():
            for new in Status.values:
                with self.subTest(old=old, new=new):
                    if new == old or new in allowed:
                        with transaction.atomic():
                            self.write(made[old], status=new)
                            transaction.set_rollback(True)
                    else:
                        with self.assertRaises(DatabaseError):
                            self.write(made[old], status=new)

    def test_status_back_then_content_is_refused_at_the_first_step(self):
        letter = self.approved()
        for status in (Status.DRAFT, Status.PENDING):
            with self.subTest(status=status):
                self.assertBlocked("numbered entry", self.write, letter, status=status)
                self.assertBlocked(
                    "numbered entry", self.write, letter, status=status, number=None, year=None, dated_on=None, subject="آخر"
                )

    def test_drafts_are_free_until_numbered(self):
        draft = self.create()
        self.write(draft, subject="آخر", addressee="غيرها")
        self.sql(f"DELETE FROM {ENTRY} WHERE id = %s", self.outgoing().pk)

    def test_upsert_does_not_bypass_the_trigger(self):
        letter = self.fresh(self.approved())
        letter.subject = "آخر"
        plain = models.QuerySet(Entry)
        with self.assertRaisesRegex(DatabaseError, "numbered entry"), transaction.atomic():
            plain.bulk_create([letter], update_conflicts=True, update_fields=["subject"], unique_fields=["id"])
        with self.assertRaisesRegex(DatabaseError, "numbered entry"), transaction.atomic():
            Entry._base_manager.filter(pk=letter.pk).update(subject="آخر")
        with self.assertRaisesRegex(DatabaseError, "DELETE blocked"), transaction.atomic():
            Entry._base_manager.filter(pk=letter.pk)._raw_delete("default")

    def test_files_and_withdrawals_never_change(self):
        entry = self.register([upload(), note()])
        row = entry.files.get(role=FileRole.ATTACHMENT)
        withdrawal = self.on_incoming("withdraw_file", row, "رُفع بالخطأ")
        for target in (row, withdrawal):
            for field in target._meta.concrete_fields:
                with self.subTest(table=target._meta.db_table, column=field.column):
                    statement = f"UPDATE {target._meta.db_table} SET {field.column} = {field.column}"
                    self.assertBlocked("append-only: UPDATE", self.sql, statement)
            with self.subTest(table=target._meta.db_table, action="delete"):
                self.assertBlocked("append-only: DELETE", self.sql, f"DELETE FROM {target._meta.db_table}")
        with self.assertRaisesRegex(DatabaseError, "append-only"), transaction.atomic():
            models.QuerySet(EntryFile).bulk_create([row], update_conflicts=True, update_fields=["sha256"], unique_fields=["id"])

    def insert_file(self, entry, role):
        values = dict(entry=entry, role=role, file="x", original_filename="x", size_bytes=1, sha256="0", uploaded_by=self.director)
        with transaction.atomic():
            return EntryFile.objects.create(**values)

    def insert_withdrawal(self, row):
        with transaction.atomic():
            return FileWithdrawal.objects.create(file=row, by=self.director, reason="سبب")

    def test_numbered_letter_takes_no_new_content(self):
        """لا يُستبدل ملف الكتاب ولا مرفقه بعد الترقيم بسحبه وإدراج غيره (§5.1)؛ والنسخة الموقّعة وحدها تُضاف وتُسحب (§9)."""
        made = [self.outgoing() for _status in range(3)]
        rows = [(entry, self.insert_file(entry, role)) for entry in made for role in FileRole if role != FileRole.SIGNED]
        for number, (entry, status) in enumerate(zip(made, (Status.APPROVED, Status.ISSUED, Status.CANCELLED)), 900):
            self.write(entry, status=status, number=number, year=2026, dated_on=DECEMBER.date(), issuer=1)
        for entry, row in rows:
            with self.subTest(status=self.fresh(entry).status, role=row.role):
                self.assertBlocked("numbered letter", self.insert_file, entry, row.role)
                self.assertBlocked("numbered letter", self.insert_withdrawal, row)
        for entry in (made[0], self.entry_of(self.issued_report())):
            self.insert_withdrawal(self.insert_file(entry, FileRole.SIGNED))
        self.assertBlocked("numbered letter", self.insert_file, self.entry_of(self.issued_report()), FileRole.ORIGINAL)

    def test_drafts_and_incoming_entries_take_and_withdraw_content(self):
        for entry in (self.outgoing(), self.pending(), self.register()):
            for role in FileRole.values:
                with self.subTest(direction=entry.direction, role=role):
                    self.insert_withdrawal(self.insert_file(entry, role))

    def test_content_of_an_unknown_entry_or_file_is_refused(self):
        """مفاتيح Django مؤجلة إلى نهاية المعاملة، فلا يُترك لها صف لم يظهر بعد: قد يكون كتاباً رُقّم."""
        self.assertBlocked("not found", self.insert_file, Entry(pk=uuid.uuid4()), FileRole.ORIGINAL)
        self.assertBlocked("not found", self.insert_withdrawal, EntryFile(pk=uuid.uuid4()))


@on_postgres
class CounterTriggerTests(SqlTestCase):
    def counter(self, direction=OUT):
        return RegisterCounter.objects.get(direction=direction)

    def test_opening_is_correctable_in_both_directions_until_the_first_grant(self):
        for value in (50, 0, 39):
            set_opening_number(OUT, value, actor=self.director, ip=IP)
            self.assertEqual((self.counter().opening_number, self.counter().last_number), (value, value))

    def test_counter_never_moves_but_one_step_forward_after_a_grant(self):
        with transaction.atomic():
            grant_number(OUT, DECEMBER.date())
            grant_number(OUT, JANUARY.date())  # سنة لاحقة أنشأها النظام بلا افتتاح
        for counter in RegisterCounter.objects.filter(direction=OUT):
            last = counter.last_number
            for values in (
                {"last_number": last - 1},
                {"last_number": last + 2},
                {"last_number": 0, "opening_number": 0},
                {"opening_number": last},
                {"opened_by_id": self.deputy.pk},
                {"opened_at": JANUARY},
                {"year": 2030},
                {"direction": "zz"},
                {"id": 999},
            ):
                with self.subTest(year=counter.year, values=values):
                    self.assertBlocked("granted", self.write, counter, **values)
            with self.subTest(year=counter.year, action="delete"):
                self.assertBlocked("granted", self.sql, f"DELETE FROM {COUNTER} WHERE id = %s", counter.pk)
            self.write(counter, last_number=last + 1)

    def test_a_numbered_entry_locks_a_counter_that_looks_untouched(self):
        self.outgoing(status=Status.APPROVED, year=2026, number=12, dated_on=DECEMBER.date())
        self.assertBlocked("granted", self.write, self.counter(), last_number=5, opening_number=5)


@on_postgres
class ReportTriggerTests(SqlTestCase):
    OFFICIAL = {
        "official_reference": "4/1/99",
        "official_dated_on": date(2026, 1, 1),
        "approved_issuer": 2,
        "approved_at": JANUARY,
    }

    def test_written_once_and_never_again(self):
        report = self.issued_report()
        for state in (ReportState.ISSUED, ReportState.CORRECTED):
            if state == ReportState.CORRECTED:
                self.corrected(report)
            for column, value in self.OFFICIAL.items():
                for new in (value, "" if column == "official_reference" else None):
                    with self.subTest(state=state, column=column, value=new):
                        self.assertBlocked("write-once", self.write, report, **{column: new})

    def test_written_only_on_the_step_that_writes_them(self):
        for state in (ReportState.DRAFT, ReportState.UNDER_REVIEW):
            report = self.make_report(state)
            for column, value in self.OFFICIAL.items():
                with self.subTest(state=state, column=column):
                    self.assertBlocked("write-once", self.write, report, **{column: value})
        approved = self.approved_report()
        for column in ("official_reference", "official_dated_on"):
            with self.subTest(state="approved", column=column):
                self.assertBlocked("write-once", self.write, approved, **{column: self.OFFICIAL[column]})

    def test_report_approved_before_the_upgrade(self):
        report = self.make_report(ReportState.APPROVED)
        self.assertEqual((report.approved_at, report.approved_issuer), (None, None))
        for values in (
            {"approved_at": JANUARY},
            {"approved_issuer": 2},
            {"state": "issued", "approved_at": JANUARY},
            {"state": "under_review"},  # ثم اعتماد جديد يكتب وقتاً لم يكن
        ):
            with self.subTest(values=values):
                self.assertBlocked("write-once", self.write, report, **values)
        self.go("report_issue", report)
        report = self.now(report)
        self.assertEqual((report.state, report.approved_issuer, report.approved_at), (ReportState.ISSUED, 1, None))
        self.assertBlocked("write-once", self.write, report, approved_at=JANUARY)
        self.assertBlocked("write-once", self.write, report, approved_issuer=2)

    def test_state_never_returns_after_approval(self):
        approved, issued = self.approved_report(), self.issued_report()
        for report, states in ((approved, ("draft", "under_review", "corrected")), (issued, ("draft", "under_review", "approved"))):
            for state in states:
                with self.subTest(old=report.state, new=state):
                    self.assertBlocked("write-once", self.write, report, state=state)


@on_postgres
class PreparerTriggerTests(SqlTestCase):
    """من مُنع بوصفه مُعِدّاً لا يزول منعه بـSQL مباشر (docs/specs/reporting.md §2.6)."""

    def test_raw_sql_changes_only_the_position(self):
        report, self.other_report, self.other_engagement = self.make_report(), self.make_report(), self.engagement
        row = ReportPreparer.objects.create(report=report, user=self.member_auditor, position=1)
        for column in ("id", "report_id", "user_id"):
            with self.subTest(column=column):
                self.assertBlocked("only the position", self.write, row, **{column: self.other(row, column)})
        self.assertBlocked("only the position", self.write, row, position=2, user_id=self.auditee.pk)
        self.assertBlocked("DELETE blocked", self.sql, f"DELETE FROM {PREPARER} WHERE id = %s", row.pk)
        for position in (2, None):
            self.write(row, position=position)
        self.assertEqual((self.now(row).user, self.now(row).report, self.now(row).position), (self.member_auditor, report, None))


@on_postgres
class PreparerMigrationTests(TransactionTestCase):
    def migrate(self, *names):
        MigrationExecutor(connection).migrate([("reports", name) for name in names])

    def delete(self):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"DELETE FROM {PREPARER}")
            return cursor.rowcount

    def test_reversed_and_reapplied(self):
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        user = make_user("creator", "auditor")
        report = PeriodicReport.objects.create(report_type="quarterly", period_year=2026, report_number=1, created_by=user)
        for _round in range(2):
            ReportPreparer.objects.create(report=report, user=user)
            with self.assertRaisesRegex(DatabaseError, "DELETE blocked"):
                self.delete()
            self.migrate("0012_report_period_and_meeting")
            self.assertEqual(self.delete(), 1)
            self.migrate("0013_report_preparers_protection")


@on_postgres
class AppRoleTests(SqlTestCase):
    """دور كما ينشئه deploy/postgres/init/01-create-app-role.sh: تعمل به الدورة كلها، ويُمنع ما لا يفعله التطبيق."""

    def setUp(self):
        super().setUp()
        self.role = f"uas_app_{uuid.uuid4().hex[:12]}"
        with connection.cursor() as cursor:
            cursor.execute(f"CREATE ROLE {self.role} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
            cursor.execute(f"GRANT USAGE ON SCHEMA public TO {self.role}")
            cursor.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA public TO {self.role}")
            cursor.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {self.role}")
        auditlog = importlib.import_module("apps.auditlog.migrations.0007_enforce_app_role_restrictions")
        with mock.patch.dict(os.environ, {"POSTGRES_APP_USER": self.role}):
            auditlog.enforce_app_role_restrictions(None, SimpleNamespace(connection=connection))
            entry_migration.restrict_app_role(None, SimpleNamespace(connection=connection))
            template_migration.restrict_app_role(None, SimpleNamespace(connection=connection))
            gap_migration.restrict_app_role(None, SimpleNamespace(connection=connection))
            referral_migration.restrict_app_role(None, SimpleNamespace(connection=connection))
            report_migration.restrict_app_role(None, SimpleNamespace(connection=connection))
            preparer_migration.restrict_app_role(None, SimpleNamespace(connection=connection))
            correction_migration.restrict_app_role(None, SimpleNamespace(connection=connection))

    def become_app(self):
        with connection.cursor() as cursor:
            cursor.execute(f"SET LOCAL ROLE {self.role}")
            cursor.execute("SELECT current_user, current_setting('is_superuser')")
            self.assertEqual(cursor.fetchone(), (self.role, "off"))

    def test_app_role_cannot_truncate(self):
        self.become_app()
        for table in (*entry_migration.REVOKED, *template_migration.REVOKED, *gap_migration.REVOKED, *referral_migration.REVOKED, REPORT, PREPARER, CORRECTION):
            with self.subTest(table=table):
                self.assertBlocked("permission denied", self.sql, f"TRUNCATE {table} CASCADE")

    def test_whole_cycle_runs_as_the_app_role_and_nothing_else_does(self):
        self.become_app()
        received = self.register([upload(), note()])
        self.on_incoming("update_incoming", received, self.data(subject="بعد التصويب"), actor=self.registrar)
        self.on_incoming("withdraw_file", received.files.get(role=FileRole.ATTACHMENT), "رُفع بالخطأ")
        for assignee in (self.member_auditor, self.preparer):
            self.refer(received, assignee, due_on=DECEMBER.date())
        self.on_incoming("close_incoming", received, "للحفظ والعلم", actor=self.preparer)
        self.reopen(received)
        self.on_incoming("close_incoming", received, "اكتمل")
        letter, report = self.issued(), self.issued_report()
        self.cancelled()
        self.sign_version(report, 1)
        self.corrected(report)
        self.sign_version(report, 2)
        self.submitted_twice()
        self.new_template_version()
        self.dismissed_gap()
        self.at(JANUARY)
        self.reopen(letter)
        self.rearchive(letter)
        self.assertTrue(self.fresh(letter).is_archived)
        self.assertTrue(self.entry_of(report).is_archived)
        for statement in (
            f"UPDATE {ENTRY} SET subject = 'x' WHERE direction = 'outgoing' AND number IS NOT NULL",
            f"DELETE FROM {ENTRY}",
            f"UPDATE {FILE} SET sha256 = 'x'",
            f"DELETE FROM {FILE}",
            f"UPDATE {WITHDRAWAL} SET reason = 'x'",
            f"DELETE FROM {WITHDRAWAL}",
            f"DELETE FROM {COUNTER}",
            f"UPDATE {COUNTER} SET last_number = 0",
            f"UPDATE {REPORT} SET official_reference = '4/1/99' WHERE official_reference <> ''",
            f"UPDATE {VERSION} SET subject = 'x' WHERE status <> 'draft'",
            f"DELETE FROM {VERSION}",
            f"UPDATE {EDITOR} SET user_id = '{self.auditee.pk}'",
            f"DELETE FROM {EDITOR}",
            f"DROP TRIGGER correspondence_template_version_frozen_trg ON {VERSION}",
            f"UPDATE {DISMISSAL} SET reason = 'x'",
            f"DELETE FROM {DISMISSAL}",
            f"DROP TRIGGER {gap_migration.TRIGGER} ON {DISMISSAL}",
            f"UPDATE {REFERRAL} SET instructions = 'x'",
            f"DELETE FROM {REFERRAL}",
            f"UPDATE {ENTRY} SET current_referral_id = NULL WHERE current_referral_id IS NOT NULL",
            f"DROP TRIGGER correspondence_referral_append_only_trg ON {REFERRAL}",
            f"DROP TRIGGER correspondence_entry_relations_trg ON {ENTRY}",
            f"UPDATE {PREPARER} SET user_id = '{self.auditee.pk}'",
            f"DROP TRIGGER reports_preparers_kept_trg ON {PREPARER}",
            f"UPDATE {CORRECTION} SET reason = 'x'",
            f"DROP TRIGGER {correction_migration.TRIGGER} ON {CORRECTION}",
            f"ALTER TABLE {ENTRY} DISABLE TRIGGER ALL",
            f"DROP TRIGGER correspondence_entry_numbered_trg ON {ENTRY}",
            f"DROP FUNCTION correspondence_entry_numbered() CASCADE",
        ):
            with self.subTest(statement=statement), self.assertRaises(DatabaseError):
                self.sql(statement)

    def submitted_twice(self):
        """إرسالان بينهما إرجاع: يعيد التطبيق ترتيب المُعدّين بلا حذف."""
        report = self.make_report(ReportState.DRAFT)
        for name, actor in (("submit_review", self.member_auditor), ("return_draft", self.division_head), ("submit_review", self.member_auditor)):
            self.go(f"report_{name}", report, actor)
        self.assertEqual(self.now(report).state, ReportState.UNDER_REVIEW)
        self.assertEqual(list(report.preparers.values_list("user", "position")), [(self.member_auditor.pk, 1)])

    def new_template_version(self):
        """مسودة تُهمل، ثم مسودة تُعدَّل وتُعايَن ويفعّلها غير كاتبها."""
        template = LetterTemplate.objects.get(key=TemplateKey.START_SCHEDULED)
        dropped = template_versions.start_draft(template.pk, actor=self.director, ip=IP)
        seen = {"seen_fingerprint": template_versions.content_fingerprint(dropped)}
        template_versions.discard(dropped.pk, actor=self.director, ip=IP, **seen)
        draft = template_versions.start_draft(template.pk, actor=self.director, ip=IP)
        texts = {**template_versions.texts_of(draft), "subject": "بدء التدقيق."}
        draft = template_versions.edit_draft(draft.pk, texts, actor=self.director, ip=IP, **seen)
        template_versions.preview(draft.pk, actor=self.deputy, ip=IP)
        seen = {"seen_fingerprint": template_versions.content_fingerprint(draft)}
        template_versions.activate(draft.pk, actor=self.deputy, ip=IP, **seen)

    def dismissed_gap(self):
        engagement = self.make_engagement(Division.CONTROL)
        Engagement.objects.filter(pk=engagement.pk).update(status="in_progress", started_at=timezone.now())
        self.assertEqual([row.engagement for row in missing_letters(self.director) if row.engagement == engagement], [engagement])
        dismiss_gap(engagement.pk, "start", "أُبلغت الجهة بكتاب ورقي سابق", actor=self.director, ip=IP)

    def test_app_role_cannot_delete_a_preparer(self):
        """بالصلاحية لا بالمحفِّز وحده: جملة لا تطابق صفاً لا يراها المحفِّز."""
        self.become_app()
        self.assertBlocked("permission denied", self.sql, f"DELETE FROM {PREPARER} WHERE false")
        self.sql(f"UPDATE {PREPARER} SET position = position WHERE false")

    def test_app_role_cannot_delete_a_correction(self):
        self.become_app()
        self.assertBlocked("permission denied", self.sql, f"DELETE FROM {CORRECTION} WHERE false")
        self.sql(f"UPDATE {CORRECTION} SET status = status WHERE false")

    def test_production_refuses_to_migrate_without_the_role(self):
        for name in ("", "bad-name", "no_such_role_here", connection.settings_dict["USER"]):
            for migration in (
                entry_migration, template_migration, gap_migration, referral_migration, report_migration, preparer_migration, correction_migration,
            ):
                editor = SimpleNamespace(connection=connection)
                with self.subTest(role=name, migration=migration.__name__):
                    with mock.patch.dict(os.environ, {"POSTGRES_APP_USER": name, "DEBUG": "1"}):
                        migration.restrict_app_role(None, editor)
                    with mock.patch.dict(os.environ, {"POSTGRES_APP_USER": name, "DEBUG": "0"}), self.assertRaises(RuntimeError):
                        migration.restrict_app_role(None, editor)


@on_postgres
class TemplateTriggerTests(SqlTestCase):
    """ما غادر المسودة لا يتغير بـSQL مباشر إلا بأرشفة المفعّلة (docs/specs/correspondence.md §7.4)."""

    def setUp(self):
        super().setUp()
        self.template = LetterTemplate.objects.get(key=TemplateKey.START_SCHEDULED)
        self.active = self.template.versions.get()

    def version(self, status, number):
        texts = template_versions.texts_of(self.active)
        return TemplateVersion.objects.create(template=self.template, version_no=number, status=status, created_by=self.director, **texts)

    def other(self, row, column):
        others = {
            "template_id": LetterTemplate.objects.exclude(pk=self.template.pk).first(),
            "created_by_id": self.auditee,
            "activated_by_id": self.auditee,
        }
        return others[column].pk if column in others else super().other(row, column)

    def test_raw_sql_cannot_change_or_delete_a_version_that_left_the_draft(self):
        columns = [field.column for field in TemplateVersion._meta.concrete_fields if field.column != "status"]
        for row in (self.active, self.version(TemplateStatus.ARCHIVED, 2), self.version(TemplateStatus.DISCARDED, 3)):
            for column in columns:
                for extra in ({}, {"status": TemplateStatus.ARCHIVED}):  # ولا مع الأرشفة نفسها
                    with self.subTest(status=row.status, column=column, extra=extra):
                        self.assertBlocked("is not a draft", self.write, row, **{column: self.other(row, column)}, **extra)
            with self.subTest(status=row.status, action="delete"):
                self.assertBlocked("DELETE blocked", self.sql, f"DELETE FROM {VERSION} WHERE id = %s", row.pk)

    def test_only_the_active_version_moves_and_only_to_the_archive(self):
        rows = (self.active, self.version(TemplateStatus.ARCHIVED, 2), self.version(TemplateStatus.DISCARDED, 3))
        for row in rows:
            for status in TemplateStatus.values:
                if (row.status, status) == (TemplateStatus.ACTIVE, TemplateStatus.ARCHIVED):
                    continue
                with self.subTest(old=row.status, new=status):
                    self.assertBlocked("is not a draft", self.write, row, status=status)
        self.write(self.active, status=TemplateStatus.ARCHIVED)

    def test_a_draft_stays_writable(self):
        self.write(self.version(TemplateStatus.DRAFT, 2), subject="آخر", status=TemplateStatus.DISCARDED)


@on_postgres
class GapDismissalTriggerTests(SqlTestCase):
    def test_raw_sql_cannot_change_or_delete_a_dismissal(self):
        """بند المستخدم واستثناء الترحيل سواء، وبدور المالك أيضاً."""
        for by in (self.director, None):
            engagement = self.make_engagement(Division.CONTROL)
            # كما يكتبها الترحيل: الحفظ العادي يرفض صفاً بلا فاعل
            [row] = GapDismissal.objects.bulk_create([GapDismissal(engagement=engagement, kind="start", reason="سبب", by=by)])
            with self.subTest(by=by):
                self.assertBlocked("append-only: UPDATE", self.sql, f"UPDATE {DISMISSAL} SET reason = 'x' WHERE id = %s", row.pk)
                self.assertBlocked("append-only: DELETE", self.sql, f"DELETE FROM {DISMISSAL} WHERE id = %s", row.pk)


@on_postgres
class ReferralTriggerTests(SqlTestCase):
    def setUp(self):
        super().setUp()
        self.entry, self.another, self.plain = (self.register(actor=self.director) for _ in range(3))
        self.referral, self.foreign = self.refer(self.entry), self.refer(self.another)

    def test_raw_sql_cannot_change_or_delete_a_referral(self):
        for field in Referral._meta.concrete_fields:
            with self.subTest(column=field.column):
                self.assertBlocked("append-only: UPDATE", self.sql, f"UPDATE {REFERRAL} SET {field.column} = {field.column}")
        self.assertBlocked("append-only: DELETE", self.sql, f"DELETE FROM {REFERRAL}")

    def test_current_referral_is_one_of_the_entry_itself(self):
        message = "belongs to another entry"
        for name, row in (("referred", self.entry), ("registered", self.plain), ("draft", self.outgoing()), ("letter", self.approved())):
            with self.subTest(name):
                self.assertBlocked(message, self.write, row, current_referral_id=self.foreign.pk)
        self.assertBlocked(message, self.write, self.plain, status="referred", current_referral_id=self.foreign.pk)
        self.assertBlocked(message, self.write, self.entry, current_referral_id=uuid.uuid4())

    def test_a_new_row_cannot_carry_the_referral_of_another(self):
        columns = ", ".join(field.column for field in Entry._meta.concrete_fields if field.column not in ("id", "number"))
        copy = f"INSERT INTO {ENTRY} (id, number, {columns}) SELECT %s, 900, {columns} FROM {ENTRY} WHERE id = %s"
        self.assertBlocked("belongs to another entry", self.sql, copy, uuid.uuid4(), self.entry.pk)

    def test_current_referral_is_never_cleared(self):
        self.on_incoming("close_incoming", self.entry, "انتهى")  # المغلق يقبل القيدُ فراغَه، فالمنع للمحفِّز وحده
        self.assertBlocked("cannot be cleared", self.write, self.entry, current_referral_id=None)

    def test_status_moves_of_a_referred_entry(self):
        referral = {"current_referral_id": self.referral.pk}
        with self.assertRaises(DatabaseError):
            self.write(self.plain, status="referred")  # بلا إحالة
        for status in Status.values:
            if status not in ("referred", "closed"):
                with self.subTest(old="referred", new=status), self.assertRaises(DatabaseError):
                    self.write(self.entry, status=status, **referral)
        self.write(self.entry, status="closed", **referral)
        self.write(self.entry, status="referred", **referral)

    def test_letters_and_drafts_have_no_referral(self):
        """ولو كانت إحالة القيد نفسه: الصادر لا يُحال."""
        draft = self.outgoing()
        own = Referral.objects.create(entry=draft, assignee=self.preparer, referred_by=self.director)
        self.assertBlocked("chk_correspondence_referral_status", self.write, draft, current_referral_id=own.pk)


@on_postgres
class ReplyTriggerTests(SqlTestCase):
    def setUp(self):
        super().setUp()
        self.received, self.another = (self.register(actor=self.director) for _ in range(2))

    def reply(self, status=Status.ISSUED, **fields):
        numbered = {"year": 2026, "number": 900 + Entry.objects.count(), "dated_on": DECEMBER.date()} if status != Status.DRAFT else {}
        return self.outgoing(kind=Kind.GENERAL, body="نص", addressee="جهة", status=status, **{"reply_to": self.received, **numbered, **fields})

    def inserted(self, row, **values):
        """نسخة من الصف بإدراج خام، بهذه القيم بدل قيمه."""
        fields = [field.column for field in Entry._meta.concrete_fields]
        values = {"id": uuid.uuid4(), "number": None if row.number is None else row.number + 50, **values}
        chosen = ", ".join("%s" if column in values else column for column in fields)
        params = [values[column] for column in fields if column in values]
        self.sql(f"INSERT INTO {ENTRY} ({', '.join(fields)}) SELECT {chosen} FROM {ENTRY} WHERE id = %s", *params, row.pk)

    def test_a_reply_answers_an_incoming_entry_only(self):
        draft, message = self.reply(Status.DRAFT), "answers an incoming entry only"
        for name, target in (("letter", self.reply().pk), ("draft", self.outgoing().pk), ("itself", draft.pk), ("missing", uuid.uuid4())):
            with self.subTest(name):
                self.assertBlocked(message, self.write, draft, reply_to_id=target)
                self.assertBlocked(message, self.inserted, draft, reply_to_id=target)
                self.assertBlocked(message, self.inserted, self.reply(), reply_to_id=target)
        self.write(draft, reply_to_id=self.another.pk)
        self.inserted(draft)

    def test_only_letters_reply(self):
        for entry in (self.received, self.entry_of(self.issued_report())):
            with self.subTest(kind=entry.kind):
                self.assertBlocked("chk_correspondence_reply_kind", self.inserted, entry, reply_to_id=self.another.pk)

    def test_closed_only_by_an_issued_final_reply_to_the_same_entry(self):
        right, message = self.reply(), "issued final reply"
        wrong = {
            "ليس رداً": self.reply(reply_to=None),
            "رد على غيره": self.reply(reply_to=self.another),
            "رد جزئي": self.reply(closes_transaction=False),
            "معتمد لم يصدر": self.reply(Status.APPROVED),
            "ملغى": self.reply(Status.CANCELLED),
            "مسودة": self.reply(Status.DRAFT),
            "وارد": self.another,
        }
        self.on_incoming("close_incoming", self.received, "انتهى")
        for name, row in wrong.items():
            with self.subTest(name):
                self.assertBlocked(message, self.write, self.received, closed_by_reply_id=row.pk)
                self.assertBlocked(message, self.inserted, self.received, closed_by_reply_id=row.pk)
        self.assertBlocked(message, self.write, self.another, status="closed", closed_by_reply_id=right.pk)
        self.write(self.received, closed_by_reply_id=right.pk)
        self.write(self.received, closed_by_reply_id=None)

    def test_the_reply_is_issued_before_its_incoming_is_closed(self):
        reply = self.reply(Status.APPROVED)
        closing = {"status": "closed", "closed_by_reply_id": reply.pk}
        self.assertBlocked("issued final reply", self.write, self.received, **closing)
        self.write(reply, status="issued")
        self.write(self.received, **closing)

    def test_an_outgoing_letter_is_never_closed_by_a_reply(self):
        self.assertBlocked("immutable|issued final reply|chk_", self.write, self.reply(), closed_by_reply_id=self.reply().pk)


@on_postgres
class CommissionTriggerTests(ReplyTriggerTests):
    """ما يرفضه المحفِّز نفسه، بتعديل خام وبإدراج، لمرقّم ولغير مرقّم."""

    test_a_reply_answers_an_incoming_entry_only = None
    test_only_letters_reply = None
    test_closed_only_by_an_issued_final_reply_to_the_same_entry = None
    test_the_reply_is_issued_before_its_incoming_is_closed = None
    test_an_outgoing_letter_is_never_closed_by_a_reply = None

    def setUp(self):
        super().setUp()
        self.planned = self.make_engagement(Division.CONTROL)
        # الجدول يشترط بند خطة للمجدولة، والمحفِّز لا يقرأ إلا علامتها
        self.sql("SET CONSTRAINTS ALL IMMEDIATE")
        self.sql("ALTER TABLE engagements_engagement DROP CONSTRAINT chk_engagement_scheduled_requires_plan_item")
        self.sql("UPDATE engagements_engagement SET is_unscheduled = false WHERE id = %s", self.planned.pk)

    def test_a_commission_is_an_incoming_of_an_unscheduled_engagement(self):
        message = "a commission is an incoming entry"
        draft, letter = self.outgoing(), self.reply(reply_to=None)
        for name, entry, engagement in (
            ("scheduled", self.received, self.planned.pk),
            ("none", self.received, None),
            ("draft", draft, self.engagement.pk),
            ("letter", letter, self.engagement.pk),
        ):
            values = {"is_commission": True, "engagement_id": engagement}
            with self.subTest(name):
                self.assertBlocked(message, self.write, entry, **values)
                self.assertBlocked(message, self.inserted, entry, **values)
        self.write(self.received, is_commission=True, engagement_id=self.engagement.pk)
        self.assertBlocked(message, self.write, self.received, engagement_id=self.planned.pk)
        self.assertBlocked(message, self.write, self.received, engagement_id=None)
        self.write(self.received, is_commission=False, engagement_id=None)

    def test_one_commission_for_an_engagement(self):
        values = {"is_commission": True, "engagement_id": self.engagement.pk}
        self.write(self.received, **values)
        self.assertBlocked("uniq_correspondence_commission", self.write, self.another, **values)
        self.assertBlocked("uniq_correspondence_commission", self.inserted, self.received, **values)

    def test_the_printed_source_is_an_incoming_and_never_changes(self):
        draft, letter = self.reply(Status.DRAFT, reply_to=None), self.reply(reply_to=None)
        for name, target in (("letter", self.reply().pk), ("draft", draft.pk), ("missing", uuid.uuid4())):
            with self.subTest(name):
                self.assertBlocked("source of a commission reference", self.write, draft, commission_source_id=target)
                self.assertBlocked("source of a commission reference", self.inserted, letter, commission_source_id=target)
        numbered = {"status": "approved", "number": 777, "year": 2026, "dated_on": DECEMBER.date()}
        self.assertBlocked("chk_correspondence_commission_source", self.write, draft, commission_source_id=self.received.pk)
        self.write(draft, commission_source_id=self.received.pk, **numbered)
        for value in (None, self.another.pk):
            self.assertBlocked("immutable", self.write, draft, commission_source_id=value)
        self.assertBlocked("immutable", self.write, letter, commission_source_id=self.received.pk)

    def test_the_reference_is_deferred_until_the_number_only(self):
        draft = self.outgoing(kind=Kind.START, body="نص", engagement=self.engagement)
        self.write(draft, defers_commission_ref=True)
        numbered = {"status": "approved", "number": 778, "year": 2026, "dated_on": DECEMBER.date()}
        self.assertBlocked("chk_correspondence_deferred_reference", self.write, draft, **numbered)
        self.write(draft, defers_commission_ref=False, **numbered)
        self.assertBlocked("immutable", self.write, draft, defers_commission_ref=True)
        self.assertBlocked("chk_correspondence_deferred_reference", self.write, self.outgoing(), defers_commission_ref=True)


class EndLetterTriggerTests(ReplyTriggerTests):
    """تقرير كتاب الانتهاء وكتاب بدئه من مهمته نفسها، بتعديل خام وبإدراج، لمرقّم ولغير مرقّم."""

    test_a_reply_answers_an_incoming_entry_only = None
    test_only_letters_reply = None
    test_closed_only_by_an_issued_final_reply_to_the_same_entry = None
    test_the_reply_is_issued_before_its_incoming_is_closed = None
    test_an_outgoing_letter_is_never_closed_by_a_reply = None

    def setUp(self):
        super().setUp()
        self.elsewhere = self.make_engagement(Division.CONTROL)
        self.start = self.outgoing(kind=Kind.START, engagement=self.engagement, body="نص")
        self.report = self.make_report(ReportState.ISSUED)
        self.draft = self.outgoing(kind=Kind.END, engagement=self.engagement, about_report=self.report, refers_to=self.start, body="نص")
        numbered = {"status": Status.APPROVED, "year": 2026, "number": 950, "dated_on": DECEMBER.date()}
        self.letter = self.outgoing(
            kind=Kind.END, engagement=self.elsewhere, body="نص", about_report=self.make_report(ReportState.CORRECTED, engagement=self.elsewhere), **numbered
        )

    def assertRefused(self, message, **values):
        # الصف نفسه بمعرّف آخر، بعد إخراج الأصل من الفريد
        self.assertBlocked(message, self.write, self.draft, **values)
        self.assertBlocked(message, self.inserted, self.draft, **{"is_deleted": True, **values})

    def test_the_report_is_an_issued_results_report_of_the_same_engagement(self):
        for name, report in {
            "of another engagement": self.letter.about_report,
            "not issued": self.make_report(ReportState.APPROVED),
            "of another type": self.make_report(ReportState.ISSUED, report_type="external_event"),
        }.items():
            with self.subTest(name):
                self.assertRefused("about an issued results report", about_report_id=report.pk)
        self.assertRefused("about an issued results report", about_report_id=None)
        self.assertRefused("about an issued results report", engagement_id=self.elsewhere.pk)
        self.write(self.draft, about_report_id=self.make_report(ReportState.CORRECTED).pk)

    def test_the_start_letter_is_of_the_same_engagement(self):
        for name, target in {
            "of another engagement": self.outgoing(kind=Kind.START, engagement=self.elsewhere, body="نص"),
            "not a start letter": self.outgoing(engagement=self.engagement),
            "an incoming": self.received,
        }.items():
            with self.subTest(name):
                self.assertRefused("refers to the start letter", refers_to_id=target.pk)
        self.write(self.draft, refers_to_id=None)

    def test_a_numbered_letter_never_moves(self):
        for values in (
            {"about_report_id": self.report.pk}, {"engagement_id": self.engagement.pk}, {"refers_to_id": self.start.pk},
            {"manual_reference": "77", "manual_reference_on": date(2025, 1, 5)},
        ):
            with self.subTest(values):
                self.assertBlocked("immutable", self.write, self.letter, **values)

    def test_issuer_manual_pair_and_uniqueness(self):
        self.write(self.draft, refers_to_id=None)
        on = date(2025, 1, 5)
        for values in ({"issuer": 2}, {"issuer": None}):
            with self.subTest(values):
                self.assertRefused("chk_correspondence_end_letter", **values)
        for values in ({"manual_reference": "77"}, {"manual_reference_on": on}):
            with self.subTest(values):
                self.assertRefused("chk_correspondence_manual_reference", **values)
        self.write(self.draft, manual_reference="77", manual_reference_on=on)
        self.assertRefused("chk_correspondence_manual_reference", refers_to_id=self.start.pk)
        self.assertBlocked("uniq_correspondence_active_end", self.inserted, self.draft)


# أعمدة 0008 و0009
LATER_COLUMNS = {
    "reply_to_id", "closes_transaction", "closed_by_reply_id", "is_commission", "commission_source_id", "defers_commission_ref",
}


def without_replies(rows):
    return [{column: value for column, value in row.items() if column not in LATER_COLUMNS} for row in rows]


@on_postgres
class ReferralMigrationTests(TransactionTestCase):
    """رجوع 0007 وعودته ببيانات 0.29.0، ورفضه متى وُجدت إحالة."""

    data = IncomingTestCase.data
    # آخر هجرات المرحلة: ما بعدها (notifications/0011) يُعكس قبلها دائماً، وله اختباره
    STAGE_END = [("notifications", "0010_correspondence_deadline_events"), ("correspondence", "0009_commissions")]

    def setUp(self):
        self.addCleanup(self.latest)
        call_command("seed_roles")
        seed_letter_templates()
        self.director = make_user("director", "head")
        self.entry = Entry.objects.create(
            direction=IN, kind=Kind.INCOMING, status=Status.REGISTERED, subject="موضوع", created_by=self.director,
            year=2026, number=901, dated_on=DECEMBER.date(),
        )
        MigrationExecutor(connection).migrate(self.STAGE_END)

    def migrate(self, name):
        MigrationExecutor(connection).migrate([("correspondence", name)])

    def latest(self):
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())

    @contextmanager
    def current_schema(self):
        """النماذج الحالية تقرأ أعمدة المراحل اللاحقة، فما يكتب بها يعمل على آخر الهجرات، ثم يُعاد إلى نهاية المرحلة."""
        self.latest()
        yield
        MigrationExecutor(connection).migrate(self.STAGE_END)

    def refer(self, assignee=None):
        with self.current_schema():
            referrals.refer(
                self.entry.pk, assignee=assignee or self.director, instructions="", due_on=None, seen_referral_id=None,
                actor=self.director, ip=IP,
            )

    def sql(self, statement):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(statement)
            return cursor.fetchall() if cursor.description else None

    def rows(self):
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT * FROM {ENTRY} ORDER BY id")
            columns = [column.name for column in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def move(self, *path):
        for status in path:
            self.sql(f"UPDATE {ENTRY} SET status = '{status}'")

    def functions(self):
        return {name for (name,) in self.sql("SELECT proname FROM pg_proc WHERE proname LIKE 'correspondence_%'")}

    def test_goes_back_and_forth_before_the_first_referral(self):
        before = self.rows()
        for _round in range(2):
            self.migrate("0006_letter_gaps")
            self.assertEqual(self.rows(), [{k: v for k, v in row.items() if k != "current_referral_id"} for row in without_replies(before)])
            self.assertNotIn(REFERRAL, connection.introspection.table_names())
            self.assertNotIn("correspondence_entry_relations", self.functions())
            self.move("closed", "registered")
            for message, statement in (("status|chk_", "status = 'referred'"), ("immutable", "number = 5")):
                with self.assertRaisesRegex(DatabaseError, message):
                    self.sql(f"UPDATE {ENTRY} SET {statement}")
            self.migrate("0007_referrals")
            self.assertEqual(self.rows(), without_replies(before))
            with self.assertRaisesRegex(DatabaseError, "immutable"):
                self.sql(f"UPDATE {ENTRY} SET number = 5")

    def test_refused_once_an_entry_was_referred(self):
        self.refer()
        rows, migrations = self.rows(), set(MigrationRecorder(connection).applied_migrations())
        for target in ("0006_letter_gaps", "0003_register_protection"):
            with self.subTest(target), self.assertRaisesRegex(RuntimeError, "0007"):
                self.migrate(target)
            self.assertEqual((self.rows(), set(MigrationRecorder(connection).applied_migrations())), (rows, migrations))


@on_postgres
class ReplyMigrationTests(ReferralMigrationTests):
    """رجوع 0008 وعودته ببيانات 0.29.0، ورفضه متى وُجد رد أو إحالة."""

    test_goes_back_and_forth_before_the_first_referral = None

    def sources(self):
        return dict(self.sql(
            "SELECT proname, prosrc FROM pg_proc WHERE proname IN ('correspondence_entry_numbered', 'correspondence_entry_relations')"
        ))

    def test_restores_the_functions_of_the_previous_migration(self):
        self.migrate("0008_replies")
        before, latest = self.rows(), self.sources()
        self.assertEqual(len(latest), 2)
        for _round in range(2):
            self.migrate("0007_referrals")
            self.assertEqual(self.rows(), without_replies(before))
            for name, sql in (
                ("correspondence_entry_numbered", referral_migration.ENTRY_FUNCTION_SQL),
                ("correspondence_entry_relations", referral_migration.RELATION_FUNCTION_SQL),
            ):
                self.assertIn(self.sources()[name].strip(), sql)
                self.assertNotIn("reply", self.sources()[name])
            with self.assertRaisesRegex(DatabaseError, "immutable"):
                self.sql(f"UPDATE {ENTRY} SET number = 5")
            self.move("closed", "registered")
            self.migrate("0008_replies")
            self.assertEqual((self.rows(), self.sources()), (before, latest))

    def test_refused_once_replies_or_referrals_exist(self):
        letter = Entry(
            direction=OUT, kind=Kind.GENERAL, status=Status.DRAFT, subject="رد", body="نص", addressee="جهة", issuer=1, created_by=self.director,
        )
        cases = {"reply": {"reply_to_id": self.entry.pk}, "partial": {"closes_transaction": False}}
        for name, fields in cases.items():
            self.sql(f"DELETE FROM {ENTRY} WHERE status = 'draft'")
            with self.current_schema():
                Entry.objects.create(**{field.attname: getattr(letter, field.attname) for field in Entry._meta.concrete_fields} | fields)
            self.assertRefusedUnchanged(name)
        self.sql(f"DELETE FROM {ENTRY} WHERE status = 'draft'")
        self.migrate("0007_referrals")  # بلا رد ولا إحالة يعود
        self.migrate("0009_commissions")
        self.refer()
        self.assertRefusedUnchanged("referral")

    def assertRefusedUnchanged(self, name):
        state = self.rows(), self.sources(), set(MigrationRecorder(connection).applied_migrations())
        for target in ("0007_referrals", "0006_letter_gaps"):
            with self.subTest(name, target=target):
                with self.assertRaisesRegex(RuntimeError, "0008"):
                    self.migrate(target)
                self.assertEqual((self.rows(), self.sources(), set(MigrationRecorder(connection).applied_migrations())), state)


@on_postgres
class CommissionMigrationTests(ReplyMigrationTests):
    """رجوع 0009 وعودته ببيانات 0008، ورفضه قبل أي تغيير متى وُجد شيء من بيانات المرحلة (0007–0009)."""

    test_refused_once_an_entry_was_referred = None
    test_refused_once_replies_or_referrals_exist = None

    def test_restores_the_functions_of_the_previous_migration(self):
        added = {"is_commission", "commission_source_id", "defers_commission_ref"}
        before, latest = self.rows(), self.sources()
        for _round in range(2):
            self.migrate("0008_replies")
            self.assertEqual(self.rows(), [{k: v for k, v in row.items() if k not in added} for row in before])
            for name, sql in (
                ("correspondence_entry_numbered", reply_migration.ENTRY_FUNCTION_SQL),
                ("correspondence_entry_relations", reply_migration.RELATION_FUNCTION_SQL),
            ):
                self.assertIn(self.sources()[name].strip(), sql)
                self.assertNotIn("commission", self.sources()[name])
            with self.assertRaisesRegex(DatabaseError, "immutable"):
                self.sql(f"UPDATE {ENTRY} SET number = 5")
            self.move("closed", "registered")
            self.migrate("0009_commissions")
            self.assertEqual((self.rows(), self.sources()), (before, latest))
        self.assertIn("commission_source_id", latest["correspondence_entry_numbered"])

    def test_refused_once_any_data_of_the_stage_exists(self):
        self.latest()  # الحارس يُستدعى مباشرة، والنماذج الحالية تقرأ أعمدة ما بعد المرحلة
        entity = AuditableEntity.objects.create(name_ar="جهة", entity_type="department", created_by=self.director)
        engagement = Engagement.objects.create(
            engagement_year=2026, sequence=1, quarter="q4", is_unscheduled=True, commission_ref="تكليف", division="financial_audit",
            title_ar="مهمة", linked_entity=entity, engagement_type="operational", audit_method="desk",
            created_by=self.director, updated_by=self.director, lead_supervisor=self.director,
        )
        letter = {
            "direction": OUT, "kind": Kind.START, "status": Status.DRAFT, "subject": "بدء", "body": "نص", "addressee": "جهة",
            "issuer": 1, "engagement": engagement, "created_by": self.director,
        }
        plain = {**letter, "kind": Kind.GENERAL, "engagement": None}
        numbered = {"status": Status.APPROVED, "number": 5, "year": 2026, "dated_on": DECEMBER.date()}
        for name, fields in (
            ("deferred", {**letter, "defers_commission_ref": True}),
            ("reply", {**plain, "reply_to": self.entry}),
            ("partial", {**plain, "closes_transaction": False}),
            ("source", {**plain, **numbered, "commission_source": self.entry}),
        ):
            with transaction.atomic():
                Entry.objects.create(**fields)
                self.assertRefused(name)
                transaction.set_rollback(True)
        with transaction.atomic():
            commissions.link_commission(engagement, self.entry.pk, actor=self.director)
            self.assertRefused("commission")
            transaction.set_rollback(True)
        MigrationExecutor(connection).migrate(self.STAGE_END)
        self.migrate("0008_replies")  # بلا شيء منها يعود
        self.migrate("0009_commissions")
        self.refer()
        state = self.rows(), self.sources()
        with self.assertRaisesRegex(RuntimeError, "0009"):
            self.migrate("0008_replies")
        self.assertEqual((self.rows(), self.sources()), state)

    def assertRefused(self, name):
        """آخر عملية في الهجرة هي أول ما يُنفَّذ عند التراجع، فلا يسبق رفضها تغيير."""
        guard = commission_migration.Migration.operations[-1]
        self.assertIs(guard.reverse_code, commission_migration.refuse_if_used)
        with self.subTest(name), self.assertRaisesRegex(RuntimeError, "0009"):
            guard.reverse_code(django_apps, None)


@on_postgres
class DeadlineEventsMigrationTests(CommissionMigrationTests):
    """هجرة أنواع التنبيهات أول ما يُعكس من المرحلة، من أي تطبيق بدأ التراجع."""

    test_restores_the_functions_of_the_previous_migration = None
    test_refused_once_any_data_of_the_stage_exists = None

    def applied(self):
        return set(MigrationRecorder(connection).applied_migrations())

    def test_goes_back_before_use_and_refuses_after_it(self):
        latest = self.applied()
        new = {("notifications", "0010_correspondence_deadline_events")}
        stage = {("correspondence", name) for name in ("0007_referrals", "0008_replies", "0009_commissions")}
        for target, gone in (
            (("notifications", "0009_correspondence_events"), new),
            (("correspondence", "0006_letter_gaps"), new | stage),
        ):
            with self.subTest(target):
                MigrationExecutor(connection).migrate([target])
                self.assertEqual(latest - self.applied(), gone)
                MigrationExecutor(connection).migrate(self.STAGE_END)
                self.assertEqual(self.applied(), latest)
        self.refer(make_user("deputy", "head", head_title="deputy"))
        rows, notices = self.rows(), self.sql("SELECT * FROM notifications_notification")
        self.assertEqual(len(notices), 1)
        for target in (("notifications", "0009_correspondence_events"), ("correspondence", "0006_letter_gaps")):
            with self.subTest(target), self.assertRaisesRegex(RuntimeError, "0007"):
                MigrationExecutor(connection).migrate([target])
            self.assertEqual((self.rows(), self.sql("SELECT * FROM notifications_notification"), self.applied()), (rows, notices, latest))


@on_postgres
class TemplateMigrationTests(TransactionTestCase):
    def migrate(self, name):
        executor = MigrationExecutor(connection)
        executor.migrate([("correspondence", name)])

    def tables(self):
        return {name for name in connection.introspection.table_names() if name.startswith("correspondence_")}

    def test_reversed_reapplied_and_refused_once_used(self):
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        seed_letter_templates()
        for _round in range(2):
            self.migrate("0003_register_protection")
            self.assertFalse(self.tables() & set(template_migration.REVOKED))
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM pg_proc WHERE proname = 'correspondence_template_version_frozen'")
                self.assertEqual(cursor.fetchone(), (0,))
            self.migrate("0004_letter_templates")
            self.assertEqual(TemplateVersion.objects.filter(status=TemplateStatus.ACTIVE).count(), 4)
            with self.assertRaisesRegex(DatabaseError, "is not a draft"), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(f"UPDATE {VERSION} SET subject = 'x'")
        call_command("seed_roles")
        template_versions.start_draft(LetterTemplate.objects.first().pk, actor=make_user("director", "head"), ip=IP)
        with self.assertRaisesRegex(RuntimeError, "0004"):
            self.migrate("0003_register_protection")
        self.assertEqual(TemplateVersion.objects.count(), 5)


@on_postgres
class ComposedMigrationTests(TransactionTestCase):
    """رجوع 0005 وعودته ببيانات في القاعدة."""

    NEW = {"body", "template_version_id", "purpose", "refers_to_id"}

    def setUp(self):
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        seed_letter_templates()
        self.user = User.objects.create(username="writer")

    def migrate(self, name):
        MigrationExecutor(connection).migrate([("correspondence", name)])

    def entry(self, **fields):
        return Entry.objects.create(
            **{"direction": OUT, "kind": Kind.READY, "status": Status.DRAFT, "issuer": 1, "subject": "موضوع", "created_by": self.user, **fields}
        )

    def rows(self):
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT * FROM {ENTRY} ORDER BY id")
            columns = [column.name for column in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def assertFrozen(self, row, column):
        with self.assertRaisesRegex(DatabaseError, "is immutable"), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"UPDATE {ENTRY} SET {column} = 'zz' WHERE id = %s", [row.pk])

    def test_goes_back_and_forth_with_the_data_of_the_previous_release(self):
        numbered = {"year": 2026, "dated_on": DECEMBER.date()}
        letter = self.entry(status=Status.APPROVED, number=900, **numbered)
        self.entry(direction=Direction.INCOMING, kind=Kind.INCOMING, status=Status.REGISTERED, number=901, **numbered)
        self.entry()
        self.migrate("0005_composed_letters")
        before = self.rows()
        for _round in range(2):
            self.migrate("0004_letter_templates")
            old = [{column: value for column, value in row.items() if column not in self.NEW} for row in before]
            self.assertEqual(self.rows(), old)
            self.assertFrozen(letter, "subject")
            self.migrate("0005_composed_letters")
            self.assertEqual(self.rows(), before)
            for column in ("subject", "body", "purpose"):
                self.assertFrozen(letter, column)
        self.assertEqual({(row["body"], row["purpose"], row["template_version_id"], row["refers_to_id"]) for row in before}, {("", "", None, None)})

    def test_refused_once_a_composed_letter_exists(self):
        applied = MigrationRecorder(connection).applied_migrations
        # المحذوف منطقياً يُحسب: نصه في القاعدة
        self.entry(kind=Kind.GENERAL, body="نص", is_deleted=True)
        self.migrate("0006_letter_gaps")  # 0.29.0، وما بعدها لا يمنع رجوعه إلا بياناته: ReferralMigrationTests
        rows, migrations = self.rows(), set(applied())
        for target in ("0004_letter_templates", "0003_register_protection"):
            with self.subTest(target), self.assertRaisesRegex(RuntimeError, "0005"):
                self.migrate(target)
            self.assertEqual(self.rows(), rows)
            self.assertEqual(set(applied()), migrations)
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
        letter = self.entry(kind=Kind.GENERAL, body="نص", status=Status.APPROVED, year=2026, number=900, dated_on=DECEMBER.date())
        self.assertFrozen(letter, "body")


@on_postgres
class ConcurrencyTests(TransactionTestCase):
    """بالخدمات و`record` الحقيقية. وما يخص اعتماد الكتاب الواحد مرتين والتقارير فمع اختبارات الصادر والتقارير."""

    data = IncomingTestCase.data

    def setUp(self):
        call_command("seed_roles")
        patcher = mock.patch("django.utils.timezone.now", return_value=DECEMBER)
        self.clock = patcher.start()
        self.addCleanup(patcher.stop)
        media = tempfile.mkdtemp(prefix="correspondence-race-")
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.director = make_user("director", "head")
        self.deputy = make_user("deputy", "head", head_title="deputy")
        self.preparer = make_user("preparer", "auditor")
        open_register()
        seed_letter_templates()

    def registering(self, files=1, actor=None):
        uploads = [other_pdf(f"letter{number}.pdf") for number in range(files)]
        return lambda: incoming.register_incoming(self.data(), uploads, actor=actor or self.preparer, ip=IP, pan_attestation=True)

    def approving(self, actor=None):
        entry = outgoing.create_ready(letter_data(), other_pdf(), actor=self.preparer, ip=IP, pan_attestation=True)
        seen = seen_now(entry)
        outgoing.submit(entry.pk, actor=self.preparer, ip=IP, **seen)
        return lambda: outgoing.approve(entry.pk, actor=actor or self.director, ip=IP, **seen)

    def opening(self, direction, value):
        return lambda: set_opening_number(direction, value, actor=self.director, ip=IP)

    def numbers(self, direction, year=2026):
        found = Entry.objects.filter(direction=direction, year=year).order_by("number").values_list("number", flat=True)
        return list(found)

    def test_two_letters_get_consecutive_numbers(self):
        for _ in range(3):
            self.assertEqual(race(self.approving(), self.approving(self.deputy)), ["ok", "ok"])
        self.assertEqual(self.numbers(OUT), [1, 2, 3, 4, 5, 6])

    def test_multi_file_registration_against_other_registration(self):
        for _ in range(3):
            actions = self.registering(files=3), self.registering(), self.approving()
            self.assertEqual(race(*actions), ["ok", "ok", "ok"])
        self.assertEqual((self.numbers(IN), self.numbers(OUT)), ([1, 2, 3, 4, 5, 6], [1, 2, 3]))
        self.assertEqual(EntryFile.objects.filter(entry__direction=IN).count(), 12)
        self.assertEqual(AuditEvent.objects.filter(event_code="incoming_registered").count(), 6)

    def test_first_two_entries_of_the_year(self):
        actions = self.registering(), self.registering(), self.approving(), self.approving()
        self.clock.return_value = MIDNIGHT
        self.assertEqual(race(*actions), ["ok"] * 4)
        self.assertEqual((self.numbers(IN, 2027), self.numbers(OUT, 2027)), ([1, 2], [1, 2]))
        self.assertEqual(RegisterCounter.objects.filter(year=2027).count(), 2)

    def test_opening_correction_against_first_grant(self):
        for direction, granting in ((OUT, self.approving()), (IN, self.registering())):
            with self.subTest(direction=direction):
                corrected, granted = race(self.opening(direction, 50), granting)
                self.assertEqual(granted, "ok")
                counter = RegisterCounter.objects.get(direction=direction)
                opening = 50 if corrected == "ok" else 0
                self.assertEqual((counter.opening_number, counter.last_number), (opening, opening + 1))
                self.assertEqual(self.numbers(direction), [opening + 1])

    def test_opening_correction_waits_for_no_lock_held_by_the_grant(self):
        """التصحيح يقفل العدّاد وينتظر حتى يتوقف المنح عنده: لو سجّل المنح حدثه قبل العدّاد لتجمّد الاثنان."""
        real_record = numbering.record
        for direction, granting in ((OUT, self.approving()), (IN, self.registering())):
            counter_locked = Event()

            def record_once_the_grant_waits(*args, **kwargs):
                counter_locked.set()
                wait_until_blocked()
                return real_record(*args, **kwargs)

            def grant():
                self.assertTrue(counter_locked.wait(10))
                granting()

            with self.subTest(direction=direction):
                with mock.patch.object(numbering, "record", side_effect=record_once_the_grant_waits):
                    self.assertEqual(race(self.opening(direction, 50), grant), ["ok", "ok"])
                self.assertEqual(self.numbers(direction), [51])

    def test_head_title_change_does_not_deadlock_with_a_correction_by_the_same_person(self):
        """التصحيح يمسك سلسلة التدقيق ثم يفحص عند التثبيت حساب فاعله، وضبط الصفة يمسك الحساب ثم ينتظر السلسلة."""
        sysadmin, chain_held = make_user("sysadmin", "sysadmin"), Event()

        def correct():
            with transaction.atomic():
                record("report_corrected", actor=self.director, ip=IP)
                chain_held.set()
                wait_until_blocked()

        def set_title():
            request = RequestFactory().post("/", {"head_title": "deputy"})
            request.user, request._messages = sysadmin, mock.Mock()
            self.assertTrue(chain_held.wait(10))
            admin_user_head_title(request, self.director.pk)

        self.assertEqual(race(correct, set_title), ["ok", "ok"])
        self.assertEqual(User.objects.get(pk=self.director.pk).head_title, "deputy")
        self.assertEqual(AuditEvent.objects.filter(event_code__in=["report_corrected", "user_head_title_changed"]).count(), 2)

    def test_content_inserted_while_the_letter_is_numbered_is_refused(self):
        """من أدرج قبل الترقيم انتظره الترقيم، ومن أدرج أثناءه انتظر نتيجته ثم رُفض."""
        approve = self.approving()
        entry = Entry.objects.get()
        original, numbered = entry.files.get(), Event()

        def approve_slowly():
            with transaction.atomic():
                approve()
                numbered.set()
                wait_until_blocked(2)

        def insert(model, **values):
            self.assertTrue(numbered.wait(10))
            model.objects.create(**values)

        def swap():
            insert(EntryFile, entry=entry, role=FileRole.ORIGINAL, file="x", original_filename="x", size_bytes=1, sha256="0", uploaded_by=self.preparer)

        def withdraw():
            insert(FileWithdrawal, file=original, by=self.preparer, reason="سبب")

        self.assertEqual(race(approve_slowly, swap, withdraw, refused=ProgrammingError), ["ok", "refused", "refused"])
        self.assertEqual(entry.files.get(), original)
        self.assertFalse(FileWithdrawal.objects.exists())

    def received(self, actor=None):
        self.registering(actor=actor)()
        return Entry.objects.filter(direction=IN).order_by("-number").first()

    def referring(self, entry, assignee, seen=None):
        return lambda: referrals.refer(
            entry.pk, assignee=assignee, instructions="", due_on=None, seen_referral_id=seen, actor=self.director, ip=IP
        )

    def test_two_referrals_together(self):
        """كلاهما رأى القيد بلا إحالة: تتم واحدة، ولا تُلغى بأخرى لم ترها."""
        for _ in range(3):
            entry = self.received()
            outcome = race(self.referring(entry, self.deputy), self.referring(entry, self.preparer))
            self.assertEqual(sorted(outcome), ["ok", "refused"])
            assignee = [self.deputy, self.preparer][outcome.index("ok")]
            entry = Entry.objects.get(pk=entry.pk)
            self.assertEqual((entry.status, entry.current_referral), (Status.REFERRED, entry.referrals.get()))
            self.assertEqual(entry.current_referral.assignee, assignee)

    def test_referral_against_closing(self):
        """بالترتيبين ينتهي القيد مغلقاً: الإغلاق بعد الإحالة يتم، والإحالة بعد الإغلاق تُرفض."""
        for refer_first in (True, False):
            entry = self.received()
            refer = self.referring(entry, self.preparer)

            def close():
                incoming.close_incoming(entry.pk, "انتهى", actor=self.deputy, ip=IP)

            with self.subTest(refer_first=refer_first):
                outcome = self.in_order(*((refer, close) if refer_first else (close, refer)))
                self.assertEqual(outcome, ["ok", "ok" if refer_first else "refused"])
                entry = self.now(entry)
                self.assertEqual(entry.status, Status.CLOSED)
                self.assertEqual(entry.current_referral is not None, refer_first)

    def test_assignee_closing_while_it_is_referred_to_another(self):
        """من سقطت إحالته أثناء انتظاره القفل لا يغلق بها: من سجّله ما زال يراه فيُمنع، ومن لا صلة له غيرها 404."""
        for registrar, refusal in ((self.preparer, PermissionDenied), (self.director, Http404)):
            entry = self.received(actor=registrar)
            first = self.referring(entry, self.preparer)()
            refer = self.referring(entry, self.deputy, first.pk)

            def close():
                incoming.close_incoming(entry.pk, "انتهى", actor=self.preparer, ip=IP)

            with self.subTest(registrar=registrar.username):
                self.assertEqual(self.in_order(refer, close, refused=refusal), ["ok", "refused"])
                self.assertEqual(self.now(entry).status, Status.REFERRED)

    def late(self):
        """وارد محال إلى المُعدّ بمهلة اليوم، ودالة تمسحه غداً."""
        entry = self.received()
        referrals.refer(
            entry.pk, assignee=self.preparer, instructions="", due_on=date(2026, 12, 20), seen_referral_id=None, actor=self.director, ip=IP
        )
        return self.now(entry), lambda: scan_correspondence_due(date(2026, 12, 21))

    def overdue_notices(self, entry):
        rows = Notification.objects.filter(event_code="correspondence_overdue", target_id=str(entry.pk))
        return sorted(rows.values_list("recipient__username", flat=True))

    def test_scan_against_closing(self):
        for scan_first in (True, False):
            entry, scan = self.late()

            def close():
                incoming.close_incoming(entry.pk, "انتهى", actor=self.preparer, ip=IP)

            with self.subTest(scan_first=scan_first):
                self.assertEqual(self.in_order(*((scan, close) if scan_first else (close, scan))), ["ok", "ok"])
                self.assertEqual(self.now(entry).status, Status.CLOSED)
                self.assertEqual(self.overdue_notices(entry), ["director", "preparer"] if scan_first else [])

    def test_scan_against_another_referral(self):
        for scan_first in (True, False):
            entry, scan = self.late()
            refer = self.referring(entry, self.deputy, entry.current_referral_id)
            with self.subTest(scan_first=scan_first):
                self.assertEqual(self.in_order(*((scan, refer) if scan_first else (refer, scan))), ["ok", "ok"])
                self.assertEqual(self.now(entry).current_referral.assignee, self.deputy)
                self.assertEqual(self.overdue_notices(entry), ["director", "preparer"] if scan_first else [])

    def test_two_scans_together(self):
        entry, scan = self.late()
        self.assertEqual(self.in_order(scan, scan), ["ok", "ok"])
        self.assertEqual(self.overdue_notices(entry), ["director", "preparer"])

    def in_order(self, first, second, **kwargs):
        """الثاني يبدأ والأول ممسك أقفاله، فيتوقف عندها حتى يثبت الأول."""
        done = Event()

        def hold():
            with transaction.atomic():
                first()
                done.set()
                wait_until_blocked()

        def follow():
            self.assertTrue(done.wait(10))
            second()

        return race(hold, follow, **kwargs)

    def replying(self, received, approve=True):
        letter = outgoing.create_ready(
            letter_data(reply_to=received), other_pdf(), actor=self.preparer, ip=IP, pan_attestation=True
        )
        if approve:
            outgoing.submit(letter.pk, actor=self.preparer, ip=IP, **seen_now(letter))
            outgoing.approve(letter.pk, actor=self.director, ip=IP, **seen_now(letter))
        return letter

    def signing(self, letter):
        return lambda: outgoing.attach_signed(
            letter.pk, other_pdf("signed.pdf"), actor=self.preparer, ip=IP, pan_attestation=True, match_attested=True
        )

    def raising(self, entry):
        return lambda: entries.reclassify(entry.pk, "top_secret", "limited_distribution", actor=self.director, ip=IP)

    def now(self, entry):
        return Entry.objects.get(pk=entry.pk)

    def test_reply_issued_against_manual_close(self):
        for reply_first in (True, False):
            received = self.received()
            letter = self.replying(received)

            def close():
                incoming.close_incoming(received.pk, "انتهى", actor=self.deputy, ip=IP)

            sign = self.signing(letter)
            with self.subTest(reply_first=reply_first):
                results = self.in_order(sign, close) if reply_first else self.in_order(close, sign)
                self.assertEqual(results, ["ok", "refused" if reply_first else "ok"])
                self.assertEqual(self.now(letter).status, Status.ISSUED)
                entry = self.now(received)
                expected = ("صدر رد نهائي", letter) if reply_first else ("انتهى", None)
                self.assertEqual((entry.status, entry.close_reason, entry.closed_by_reply), (Status.CLOSED, *expected))
                self.assertEqual(AuditEvent.objects.filter(event_code="incoming_closed", object_id=str(received.pk)).count(), 1)

    def test_reply_issued_against_another_referral(self):
        for reply_first in (True, False):
            received = self.received()
            first = self.referring(received, self.deputy)()
            letter = self.replying(received)
            sign, refer = self.signing(letter), self.referring(received, self.preparer, first.pk)
            with self.subTest(reply_first=reply_first):
                results = self.in_order(sign, refer) if reply_first else self.in_order(refer, sign)
                self.assertEqual(results, ["ok", "refused" if reply_first else "ok"])
                entry = self.now(received)
                self.assertEqual((entry.status, entry.closed_by_reply), (Status.CLOSED, letter))
                self.assertEqual(entry.current_referral.assignee, self.deputy if reply_first else self.preparer)

    def test_reply_issued_against_raising_its_incoming(self):
        for reply_first in (True, False):
            received = self.received()
            letter = self.replying(received)
            actions = [self.signing(letter), self.raising(received)]
            with self.subTest(reply_first=reply_first):
                self.assertEqual(self.in_order(*(actions if reply_first else reversed(actions))), ["ok", "ok"])
                self.assertEqual((self.now(letter).status, self.now(received).closed_by_reply), (Status.ISSUED, letter))
                self.assertEqual({self.now(received).classification, self.now(letter).classification}, {"top_secret"})

    def test_changing_the_incoming_against_raising_either(self):
        """المرفوع هو القديم أو الجديد: الرد على وارد رُفع لا يبقى دونه أياً كان السابق."""
        for raised, change_first in ((which, first) for which in ("old", "new") for first in (True, False)):
            old, new = self.received(), self.received()
            letter = self.replying(old, approve=False)
            seen = seen_now(letter)["seen_reply"]

            def change():
                outgoing.set_reply(letter.pk, new.pk, True, seen_reply=seen, actor=self.preparer, ip=IP)

            actions = [change, self.raising(old if raised == "old" else new)]
            with self.subTest(raised=raised, change_first=change_first):
                self.assertEqual(self.in_order(*(actions if change_first else reversed(actions))), ["ok", "ok"])
                # تبع القديم إن رُفع وهو رد عليه، ولا يتبعه بعد أن تركه
                expected = "secret" if raised == "old" and change_first else "top_secret"
                self.assertEqual((self.now(letter).reply_to, self.now(letter).classification), (new, expected))

    def engagement(self, reference="تكليف", **fields):
        entity, _new = AuditableEntity.objects.get_or_create(name_ar="جهة", entity_type="department", created_by=self.director)
        return Engagement.objects.create(
            engagement_year=2026, sequence=next_sequence(2026), quarter="q4", is_unscheduled=True, commission_ref=reference,
            division="financial_audit", title_ar="مهمة", linked_entity=entity, engagement_type="operational", audit_method="desk",
            created_by=self.director, updated_by=self.director, lead_supervisor=self.director, **fields,
        )

    def commissioning(self, received):
        """خطوات إنشاء المهمة من وارد كما في صفحتها، على مهمة محفوظة."""
        engagement = self.engagement(commissions.NEUTRAL_REFERENCE)

        def create():
            with transaction.atomic():
                entry = commissions.link_commission(engagement, received.pk, actor=self.director)
                engagement.commission_ref = commissions.commission_text(entry)
                engagement.save()
                commissions.record_commission(entry, actor=self.director, ip=IP)

        return engagement, create

    def commissioned(self):
        received = incoming.register_incoming(
            self.data(their_number="9/1/245"), [other_pdf()], actor=self.preparer, ip=IP, pan_attestation=True
        )
        engagement, create = self.commissioning(received)
        create()
        Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.IN_PROGRESS, started_at=DECEMBER)
        engagement.refresh_from_db()
        self.assertNotEqual(engagement.commission_ref, commissions.NEUTRAL_REFERENCE)
        return received, engagement

    def start_letter(self, engagement):
        return create_start_draft(engagement.pk, actor=self.director, ip=IP)

    def assertNeutral(self, engagement):
        self.assertEqual(Engagement.objects.get(pk=engagement.pk).commission_ref, commissions.NEUTRAL_REFERENCE)

    def test_two_engagements_for_one_incoming(self):
        received = self.received()
        (first, create_first), (second, create_second) = self.commissioning(received), self.commissioning(received)
        self.assertEqual(self.in_order(create_first, create_second), ["ok", "refused"])
        self.assertEqual((self.now(received).engagement, self.now(received).is_commission), (first, True))
        self.assertNeutral(second)
        self.assertEqual(AuditEvent.objects.filter(event_code="entry_commission_linked").count(), 1)

    def test_raise_against_creating_the_engagement(self):
        for raise_first in (True, False):
            received = self.received()
            engagement, create = self.commissioning(received)
            actions = [self.raising(received), create]
            with self.subTest(raise_first=raise_first):
                results = self.in_order(*(actions if raise_first else reversed(actions)))
                # من رفع ولم يرَ الربط يعيد المحاولة، فلا يُترك مرجع في مهمة لم تُقفل
                self.assertEqual(results, ["ok", "ok" if raise_first else "refused"])
                self.assertEqual(self.now(received).classification, "top_secret" if raise_first else "secret")
                if not raise_first:
                    self.raising(received)()
                self.assertNeutral(engagement)

    def test_raise_against_creating_the_start_letter(self):
        for raise_first in (True, False):
            received, engagement = self.commissioned()
            actions = [self.raising(received), lambda: self.start_letter(engagement)]
            with self.subTest(raise_first=raise_first):
                self.assertEqual(self.in_order(*(actions if raise_first else reversed(actions))), ["ok", "ok"])
                self.assertNeutral(engagement)
                letter = Entry.objects.get(kind=Kind.START, engagement=engagement)
                self.assertIn(commissions.NEUTRAL_REFERENCE, letter.printed_body)
                self.assertNotIn(received.their_number, letter.printed_body)

    def test_raise_against_approving_the_start_letter(self):
        for raise_first in (True, False):
            received, engagement = self.commissioned()
            letter = self.start_letter(engagement)
            seen = seen_now(letter)
            outgoing.submit(letter.pk, actor=self.director, ip=IP, **seen)

            def approve():
                with mock.patch(RENDER, return_value=PDF):
                    outgoing.approve(letter.pk, actor=self.director, ip=IP, **seen)

            actions, numbers = [self.raising(received), approve], self.numbers(OUT)
            with self.subTest(raise_first=raise_first):
                results = self.in_order(*(actions if raise_first else reversed(actions)))
                self.assertEqual(results, ["ok", "refused" if raise_first else "ok"])
                self.assertNeutral(engagement)
                letter = self.now(letter)
                if raise_first:
                    self.assertEqual((letter.status, letter.commission_source), (Status.DRAFT, None))
                    self.assertEqual(self.numbers(OUT), numbers)
                    self.assertNotIn(received.their_number, letter.printed_body)
                else:
                    self.assertEqual((letter.status, letter.commission_source), (Status.APPROVED, received))
                    self.assertEqual(letter.classification, "top_secret")

    def test_raise_against_lowering_the_printed_letter(self):
        for raise_first in (True, False):
            received, engagement = self.commissioned()
            letter = self.start_letter(engagement)
            outgoing.submit(letter.pk, actor=self.director, ip=IP, **seen_now(letter))
            with mock.patch(RENDER, return_value=PDF):
                outgoing.approve(letter.pk, actor=self.director, ip=IP, **seen_now(letter))
            self.assertEqual(self.now(letter).commission_source, received)

            def lower():
                entries.reclassify(letter.pk, "restricted", "limited_distribution", actor=self.director, ip=IP)

            actions = [self.raising(received), lower]
            with self.subTest(raise_first=raise_first):
                results = self.in_order(*(actions if raise_first else reversed(actions)))
                self.assertEqual(results, ["ok", "refused" if raise_first else "ok"])
                self.assertEqual(self.now(letter).classification, "top_secret")

    def test_raise_against_unlinking(self):
        for raise_first in (True, False):
            received, engagement = self.commissioned()
            letter = self.start_letter(engagement)
            outgoing.submit(letter.pk, actor=self.director, ip=IP, **seen_now(letter))

            def unlink():
                entries.link_engagement(received.pk, None, actor=self.director, ip=IP)

            actions = [self.raising(received), unlink]
            with self.subTest(raise_first=raise_first):
                results = self.in_order(*(actions if raise_first else reversed(actions)))
                self.assertEqual(results, ["ok", "ok" if raise_first else "refused"])
                self.assertNeutral(engagement)
                self.assertEqual(self.now(letter).status, Status.DRAFT)
                returned = AuditEvent.objects.filter(event_code="outgoing_returned", object_id=str(letter.pk))
                self.assertEqual(returned.count(), 1)

    def test_reopen_against_rearchive(self):
        self.approving()()
        entry = Entry.objects.get()
        outgoing.attach_signed(
            entry.pk, other_pdf("signed.pdf"), actor=self.director, ip=IP, pan_attestation=True, match_attested=True
        )
        self.clock.return_value = JANUARY

        def reopen():
            entries.reopen(entry.pk, "ورد ملحق", actor=self.deputy, ip=IP)

        def rearchive():
            entries.rearchive(entry.pk, actor=self.director, ip=IP)

        for _ in range(4):
            was_open = Entry.objects.get().reopened_at is not None
            reopened, rearchived = race(reopen, rearchive)
            # الذي يناسب الحالة الأولى يتم دائماً، والآخر يتم إن جاء بعده وحده
            self.assertEqual(rearchived if was_open else reopened, "ok")
            both = (reopened, rearchived) == ("ok", "ok")
            self.assertEqual(Entry.objects.get().reopened_at is not None, was_open if both else not was_open)
        events = AuditEvent.objects.filter(event_code__in=["entry_reopened", "entry_rearchived"])
        self.assertEqual(Entry.objects.get().status, Status.ISSUED)
        self.assertGreaterEqual(events.count(), 4)

    def previewed_draft(self):
        """مسودة كتبها المدير وعاينها، فيفعّلها الوكيل ومدير ثالث."""
        template = LetterTemplate.objects.get(key=TemplateKey.START_SCHEDULED)
        draft = template_versions.start_draft(template.pk, actor=self.director, ip=IP)
        with mock.patch.object(template_versions, "render_letter_pdf", return_value=b"%PDF"):
            template_versions.preview(draft.pk, actor=self.director, ip=IP)
        return draft, {"seen_fingerprint": template_versions.content_fingerprint(draft)}

    def template_states(self, draft):
        """حالات القالب بعد السباق: مفعّلة واحدة دائماً."""
        states = list(draft.template.versions.values_list("status", flat=True))
        self.assertEqual(states.count(TemplateStatus.ACTIVE), 1)
        return TemplateVersion.objects.get(pk=draft.pk)

    def test_template_activation_against_an_edit(self):
        for number in range(4):
            draft, seen = self.previewed_draft()
            texts = {**template_versions.texts_of(draft), "subject": f"موضوع {number}"}

            def activate():
                template_versions.activate(draft.pk, actor=self.deputy, ip=IP, **seen)

            def edit():
                template_versions.edit_draft(draft.pk, texts, actor=self.director, ip=IP, **seen)

            results = race(activate, edit)
            version = self.template_states(draft)
            # الثاني يُرفض دائماً، ولا يُفعَّل نص لم يُعايَن
            self.assertCountEqual(results, ["ok", "refused"])
            if results[0] == "ok":
                self.assertEqual((version.status, version.subject), (TemplateStatus.ACTIVE, draft.subject))
            else:
                self.assertEqual((version.status, version.subject, version.previewed_at), (TemplateStatus.DRAFT, texts["subject"], None))
                seen = {"seen_fingerprint": template_versions.content_fingerprint(version)}
                template_versions.discard(draft.pk, actor=self.director, ip=IP, **seen)

    def test_two_template_activations(self):
        third = make_user("third", "head", head_title="deputy")
        for _ in range(3):
            draft, seen = self.previewed_draft()
            before = AuditEvent.objects.filter(event_code="letter_template_activated").count()
            actions = [
                lambda actor=actor: template_versions.activate(draft.pk, actor=actor, ip=IP, **seen) for actor in (self.deputy, third)
            ]
            self.assertCountEqual(race(*actions), ["ok", "refused"])
            self.assertEqual(self.template_states(draft).status, TemplateStatus.ACTIVE)
            self.assertEqual(AuditEvent.objects.filter(event_code="letter_template_activated").count(), before + 1)

    def test_template_discard_against_an_edit(self):
        for number in range(4):
            draft, seen = self.previewed_draft()
            texts = {**template_versions.texts_of(draft), "subject": f"موضوع {number}"}

            def discard():
                template_versions.discard(draft.pk, actor=self.deputy, ip=IP, **seen)

            def edit():
                template_versions.edit_draft(draft.pk, texts, actor=self.deputy, ip=IP, **seen)

            results = race(discard, edit)
            version = self.template_states(draft)
            self.assertCountEqual(results, ["ok", "refused"])
            edited_by_deputy = TemplateEditor.objects.filter(version=draft, user=self.deputy).exists()
            if results[0] == "ok":
                self.assertEqual((version.status, version.subject, edited_by_deputy), (TemplateStatus.DISCARDED, draft.subject, False))
            else:
                self.assertEqual((version.status, version.subject, edited_by_deputy), (TemplateStatus.DRAFT, texts["subject"], True))
                seen = {"seen_fingerprint": template_versions.content_fingerprint(version)}
                template_versions.discard(draft.pk, actor=self.director, ip=IP, **seen)
