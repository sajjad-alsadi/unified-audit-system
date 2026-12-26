"""نطاق رؤية سجل البريد وتقييد «سري للغاية» (docs/specs/correspondence.md §10)."""
from django.contrib.auth.models import AnonymousUser
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import Division, Permission, User, UserPermission
from apps.correspondence.access import can_edit_record, linkable_engagements, visible_entries
from apps.correspondence.models import (
    Classification,
    Direction,
    Entry,
    EntryParticipant,
    Issuer,
    Kind,
    Status,
)
from apps.correspondence.numbering import today
from apps.engagements.models import Engagement, EngagementMember, next_sequence
from apps.universe.models import AuditableEntity, EntityType
from tests.base import BaseUserTestCase, make_role, make_user

TOP_SECRET = Classification.TOP_SECRET
OPEN_CLASSIFICATIONS = [value for value in Classification.values if value != TOP_SECRET]


class AccessTestCase(BaseUserTestCase):
    """شعبة المهمة IT؛ والمُعدّ والمراجع والموقّع من شعب أخرى فلا يرون إلا بصفتهم الشخصية."""

    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        it, financial = Division.IT_PAYMENT_SYSTEMS, Division.FINANCIAL_AUDIT
        settlements = Division.SETTLEMENTS_RECONCILIATION
        self.users = {
            "director": make_user("director", "head"),
            "deputy": make_user("deputy", "head", head_title="deputy"),
            "division_head": make_user("division_head", "supervisor", division=it),
            "other_head": make_user("other_head", "supervisor", division=financial),
            "member_auditor": make_user("member_auditor", "auditor", division=it),
            "other_auditor": make_user("other_auditor", "auditor", division=it),
            "preparer": make_user("preparer", "auditor", division=settlements),
            "reviewer": make_user("reviewer", "supervisor", division=settlements),
            "signatory": make_user("signatory", "supervisor", division=Division.CONTROL),
            "viewer": make_user("viewer", "viewer"),
            "sysadmin": make_user("sysadmin", "sysadmin"),
            "auditee": make_user("auditee", "auditee"),
        }
        for name, user in self.users.items():
            setattr(self, name, user)
        self.entity = AuditableEntity.objects.create(name_ar="جهة", name_en="Entity", entity_type=EntityType.values[0])
        self.engagement = self.make_engagement(it)
        self.add_member(self.engagement, self.member_auditor)
        self.numbers = iter(range(1, 1000))

    def make_engagement(self, division, **extra):
        return Engagement.objects.create(
            **{
                "engagement_year": 2026,
                "sequence": next_sequence(2026),
                "quarter": "q4",
                "is_unscheduled": True,
                "commission_ref": "تكليف",
                "division": division,
                "title_ar": "مهمة",
                "linked_entity": self.entity,
                "engagement_type": "technical",
                "audit_method": "desk",
                "lead_supervisor": self.director,
                **extra,
            }
        )

    def add_member(self, engagement, user):
        return EngagementMember.objects.create(engagement=engagement, user=user)

    def outgoing(self, **fields):
        return Entry.objects.create(
            **{
                "direction": Direction.OUTGOING,
                "kind": Kind.READY,
                "status": Status.DRAFT,
                "issuer": Issuer.DIRECTOR,
                "subject": "موضوع",
                "created_by": self.director,
                **fields,
            }
        )

    def incoming(self, **fields):
        return Entry.objects.create(
            **{
                "direction": Direction.INCOMING,
                "kind": Kind.INCOMING,
                "status": Status.REGISTERED,
                "year": today().year,
                "number": next(self.numbers),
                "dated_on": today(),
                "subject": "موضوع",
                "created_by": self.director,
                **fields,
            }
        )

    def linked_letter(self, **fields):
        """كتاب برمز شعبة الرقابة مرتبط بالمهمة، فيه كل الصفات الشخصية."""
        return self.outgoing(
            **{
                "issuer": Issuer.CONTROL,
                "signatory": self.signatory,
                "created_by": self.preparer,
                "review_requested_from": self.reviewer,
                "engagement": self.engagement,
                **fields,
            }
        )

    def who_sees(self, entry):
        """كل من يرى القيد من مستخدمي القاعدة كلهم، لا من عيّنة."""
        return {
            user.username
            for user in User.objects.select_related("role")
            if visible_entries(user).filter(pk=entry.pk).exists()
        }

    def assertSees(self, user, *entries):
        """المجموعة المرئية كاملة وبلا تكرار."""
        self.assertCountEqual([entry.pk for entry in visible_entries(user)], [entry.pk for entry in entries])


class VisibleEntriesTests(AccessTestCase):
    def test_secret_scope(self):
        expected = {
            "director", "deputy", "division_head", "member_auditor", "preparer", "reviewer", "signatory",
        }
        for classification in OPEN_CLASSIFICATIONS:
            with self.subTest(classification=classification):
                self.assertEqual(self.who_sees(self.linked_letter(classification=classification)), expected)

    def test_top_secret_scope(self):
        entry = self.linked_letter(classification=TOP_SECRET)
        self.assertEqual(self.who_sees(entry), {"director", "deputy", "preparer", "reviewer", "signatory"})

    def test_raising_classification_takes_effect_at_once(self):
        entry = self.linked_letter()
        self.assertSees(self.member_auditor, entry)
        entry.classification = TOP_SECRET
        entry.save()
        self.assertSees(self.member_auditor)
        self.assertSees(self.division_head)

    def test_incoming_registrar_sees_it_and_link_opens_it_to_the_team(self):
        entry = self.incoming(created_by=self.preparer)
        self.assertEqual(self.who_sees(entry), {"director", "deputy", "preparer"})
        entry.engagement = self.engagement
        entry.save()
        self.assertEqual(
            self.who_sees(entry), {"director", "deputy", "preparer", "division_head", "member_auditor"}
        )

    def test_top_secret_incoming_is_for_registrar_and_directors(self):
        entry = self.incoming(created_by=self.preparer, engagement=self.engagement, classification=TOP_SECRET)
        self.assertEqual(self.who_sees(entry), {"director", "deputy", "preparer"})

    def test_actual_reviewer_and_participant_see_every_classification(self):
        for classification in Classification.values:
            with self.subTest(classification=classification):
                entry = self.outgoing(reviewed_by=self.reviewer, classification=classification)
                EntryParticipant.objects.create(entry=entry, user=self.member_auditor)
                expected = {"director", "deputy", "reviewer", "member_auditor"}
                if classification != TOP_SECRET:
                    # المشارك مُعدّ، فيرى مسؤول شعبته ما شارك في إعداده
                    expected.add("division_head")
                self.assertEqual(self.who_sees(entry), expected)

    def test_signatory_sees_only_letters_of_the_division_he_heads(self):
        """موقّع بقي في الحقل بعد تغيير المُصدِر، إلى المدير أو إلى شعبة أخرى، لا صفة له."""
        for issuer in Issuer:
            with self.subTest(issuer=issuer):
                entry = self.outgoing(issuer=issuer, signatory=self.signatory, classification=TOP_SECRET)
                expected = {"director", "deputy"} | ({"signatory"} if issuer == Issuer.CONTROL else set())
                self.assertEqual(self.who_sees(entry), expected)

    def test_signatory_who_moved_or_was_demoted_loses_sight(self):
        """الصفة بحسب الشعبة والدور الآن، ولو كان الكتاب مرقّماً."""
        fields = {"issuer": Issuer.CONTROL, "signatory": self.signatory, "classification": TOP_SECRET}
        draft = self.outgoing(**fields)
        numbered = self.outgoing(
            **fields, status=Status.APPROVED, year=today().year, number=next(self.numbers), dated_on=today()
        )
        control = {"division": Division.CONTROL}
        cases = {
            "current": ({**control, "role": make_role("supervisor")}, True),
            "moved": ({"division": Division.FINANCIAL_AUDIT, "role": make_role("supervisor")}, False),
            "no_division": ({"division": "", "role": make_role("supervisor")}, False),
            "demoted": ({**control, "role": make_role("auditor")}, False),
        }
        for name, (account, sees) in cases.items():
            User.objects.filter(pk=self.signatory.pk).update(**account)
            for entry in (draft, numbered):
                with self.subTest(case=name, status=entry.status):
                    expected = {"director", "deputy"} | ({"signatory"} if sees else set())
                    self.assertEqual(self.who_sees(entry), expected)

    def test_supervisor_sees_entries_prepared_by_division_members(self):
        entry = self.outgoing(created_by=self.member_auditor)
        self.assertEqual(self.who_sees(entry), {"director", "deputy", "member_auditor", "division_head"})
        hidden = self.outgoing(created_by=self.member_auditor, classification=TOP_SECRET)
        self.assertEqual(self.who_sees(hidden), {"director", "deputy", "member_auditor"})

    def test_incoming_registered_by_division_member_is_not_prepared(self):
        """§10 تفرّق بين «سجّله» و«أعدّه»: ما أعدّه أعضاء الشعبة هو الصادر."""
        entry = self.incoming(created_by=self.member_auditor)
        self.assertEqual(self.who_sees(entry), {"director", "deputy", "member_auditor"})

    def test_director_with_leftover_division_is_not_a_division_member(self):
        """الترقية إلى معاون لا تمسح الشعبة، فلا ينكشف ما يعدّه لمسؤولها."""
        User.objects.filter(pk=self.deputy.pk).update(division=self.division_head.division)
        entry = self.outgoing(created_by=self.deputy)
        self.assertEqual(self.who_sees(entry), {"director", "deputy"})

    def test_blank_division_matches_nobody(self):
        supervisor = make_user("no_division_head", "supervisor")
        colleague = make_user("no_division_auditor", "auditor")
        self.outgoing(created_by=colleague)
        self.linked_letter()
        self.assertSees(supervisor)
        self.add_member(self.engagement, supervisor)
        self.assertSees(supervisor, Entry.objects.get(engagement=self.engagement))

    def test_supervisor_member_of_another_division_engagement(self):
        entry = self.linked_letter()
        self.assertSees(self.other_head)
        self.add_member(self.engagement, self.other_head)
        self.assertSees(self.other_head, entry)

    def test_report_entry_without_engagement_visible_to_preparer_and_division_head(self):
        entry = self.outgoing(kind=Kind.REPORT, created_by=self.member_auditor)
        self.assertEqual(self.who_sees(entry), {"director", "deputy", "member_auditor", "division_head"})

    def test_granted_refer_does_not_reveal_division_entries(self):
        entry = self.linked_letter()
        for code in ("correspondence.refer", "correspondence.review", "correspondence.approve"):
            UserPermission.objects.create(
                user=self.other_auditor, permission=Permission.objects.get(code=code)
            )
        user = User.objects.get(pk=self.other_auditor.pk)
        self.assertTrue(user.has_permission("correspondence.refer"))
        self.assertSees(user)
        self.assertNotIn("other_auditor", self.who_sees(entry))

    def test_no_view_permission_sees_nothing_even_its_own(self):
        for user in (self.viewer, self.sysadmin, self.auditee, AnonymousUser()):
            with self.subTest(user=str(user)):
                if user.pk:
                    self.outgoing(created_by=user)
                    UserPermission.objects.create(
                        user=user, permission=Permission.objects.get(code="correspondence.view")
                    )
                    user = User.objects.get(pk=user.pk)
                self.assertSees(user)
                self.assertFalse(linkable_engagements(user).exists())
        make_role("auditor").role_permissions.filter(permission__code="correspondence.view").delete()
        self.outgoing(created_by=self.preparer)
        self.assertSees(User.objects.get(pk=self.preparer.pk))

    def test_deleted_drafts_are_hidden(self):
        kept, deleted = self.linked_letter(), self.linked_letter(is_deleted=True)
        self.assertEqual(self.who_sees(deleted), set())
        self.assertSees(self.director, kept)

    def test_deleted_engagement_gives_no_scope_but_keeps_personal_and_director_access(self):
        entry = self.linked_letter()
        self.engagement.delete()
        self.assertEqual(self.who_sees(entry), {"director", "deputy", "preparer", "reviewer", "signatory"})

    def test_no_duplicate_rows_for_multi_membership(self):
        """صفات كثيرة ومشاركون وأعضاء كثر: كل قيد مرة واحدة، والعدّ مطابق."""
        for user in (self.division_head, self.other_auditor, self.reviewer):
            self.add_member(self.engagement, user)
        entry = self.linked_letter(created_by=self.division_head, review_requested_from=self.division_head)
        for user in (self.division_head, self.member_auditor, self.other_auditor):
            EntryParticipant.objects.create(entry=entry, user=user)
        for user in (self.division_head, self.member_auditor, self.director):
            with self.subTest(user=user.username):
                self.assertSees(user, entry)
                self.assertEqual(visible_entries(user).count(), 1)

    def test_query_count_is_constant(self):
        def names(username):
            user = User.objects.get(username=username)
            return len(list(visible_entries(user)))

        usernames = ("director", "division_head", "member_auditor")
        self.linked_letter()
        for size in (1, 12):
            while Entry.objects.count() < size:
                self.linked_letter()
            for username in usernames:
                with self.subTest(size=size, username=username), self.assertNumQueries(4):
                    # المستخدم، ودوره، وصلاحياته، ثم القيود باستعلام واحد
                    self.assertEqual(names(username), size)


class LinkableEngagementsTests(AccessTestCase):
    def assertLinkable(self, user, *engagements):
        self.assertCountEqual(linkable_engagements(user), engagements)

    def test_linkable_engagements_follow_the_same_scope(self):
        financial = self.make_engagement(Division.FINANCIAL_AUDIT)
        self.add_member(financial, self.division_head)
        self.add_member(financial, self.reviewer)
        self.make_engagement(Division.IT_PAYMENT_SYSTEMS, is_deleted=True)
        self.assertLinkable(self.director, self.engagement, financial)
        self.assertLinkable(self.deputy, self.engagement, financial)
        self.assertLinkable(self.division_head, self.engagement, financial)
        self.assertLinkable(self.other_head, financial)
        self.assertLinkable(self.reviewer, financial)
        self.assertLinkable(self.member_auditor, self.engagement)
        for user in (self.other_auditor, self.preparer, self.signatory, self.viewer, self.sysadmin, self.auditee):
            with self.subTest(user=user.username):
                self.assertLinkable(user)

    def test_personal_access_to_an_entry_does_not_open_its_engagement(self):
        self.linked_letter()
        self.assertLinkable(self.preparer)
        self.assertLinkable(self.reviewer)


class CanEditRecordTests(AccessTestCase):
    def who_edits(self, entry):
        return {user.username for user in User.objects.select_related("role") if can_edit_record(user, entry)}

    def test_registrar_until_closed_then_directors(self):
        entry = self.incoming(created_by=self.preparer, engagement=self.engagement)
        self.assertEqual(self.who_edits(entry), {"preparer"})
        entry.status = Status.CLOSED
        entry.save()
        self.assertEqual(self.who_edits(entry), {"director", "deputy"})

    def test_reopened_record_stays_with_directors(self):
        entry = self.incoming(created_by=self.preparer, reopened_at=timezone.now())
        self.assertEqual(entry.status, Status.REGISTERED)
        self.assertEqual(self.who_edits(entry), {"director", "deputy"})

    def test_outgoing_is_not_an_incoming_record(self):
        self.assertEqual(self.who_edits(self.linked_letter()), set())

    def test_entry_must_be_visible(self):
        entry = self.incoming(created_by=self.preparer)
        User.objects.filter(pk=self.preparer.pk).update(role=make_role("viewer"))
        self.assertFalse(can_edit_record(User.objects.get(pk=self.preparer.pk), entry))
        self.assertFalse(can_edit_record(AnonymousUser(), entry))
