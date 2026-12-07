"""زرع بيانات تجريبية متكاملة للإطلاق المحلي — إضافي فقط وقابل لإعادة التنفيذ.

الاستخدام:
    python manage.py seed_demo
    python manage.py seed_demo --password "كلمة-مرور-تجريبية"

لا يحذف الأمر أي سجل قائم ولا يعدّله؛ يعيد استخدام السجلات التي تحمل المفاتيح
التجريبية نفسها عند إعادة التشغيل. الحسابات الجديدة تُنشأ بلا MFA لتجربة مسار
التسجيل الإلزامي عند أول دخول.
"""

import secrets
from datetime import date, timedelta

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Division
from apps.accounts.models import Role
from apps.accounts.models import User
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import EngagementStatus
from apps.engagements.models import IndependenceDeclaration
from apps.engagements.models import ProgramStatus
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.findings.models import Finding
from apps.findings.models import FindingType
from apps.findings.models import FollowupRound
from apps.findings.models import FollowupRoundStatus
from apps.findings.models import Impact as FindingImpact
from apps.findings.models import Likelihood as FindingLikelihood
from apps.findings.models import Recommendation
from apps.findings.models import RiskCategory
from apps.findings.models import Source
from apps.findings.models import Status as FindingStatus
from apps.notifications import scan as notifications_scan
from apps.periodic_review.models import PeriodicReview
from apps.periodic_review.models import Result as ReviewResult
from apps.periodic_review.models import TransactionType
from apps.planning.models import AnnualPlan
from apps.planning.models import AuditMethod
from apps.planning.models import AuditType
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.planning.models import PlanStatus
from apps.planning.models import Quarter
from apps.reports.models import PeriodicReport
from apps.reports.models import RecipientEntity
from apps.reports.models import ReportDistribution
from apps.reports.models import ReportState
from apps.reports.models import ReportTextVersion
from apps.reports.models import ReportType
from apps.reports.models import ReportVersion
from apps.reports.models import TextKey
from apps.responses.models import ManagementResponse
from apps.responses.models import ReviewDecision
from apps.responses.models import Stance
from apps.settings_i18n.models import OfficialHoliday
from apps.settings_i18n.models import SystemSettings
from apps.tasks.models import Status as TaskStatus
from apps.tasks.models import Task
from apps.universe.models import AuditableEntity
from apps.universe.models import EntityType
from apps.universe.models import Impact
from apps.universe.models import Likelihood
from apps.universe.models import PriorityFactor
from apps.universe.models import RiskAssessment
from apps.workpapers.models import Status as WorkpaperStatus
from apps.workpapers.models import Workpaper

DEMO_PLAN_TITLE = "الخطة السنوية للتدقيق الداخلي 2027 (بيانات تجريبية)"
DEMO_PLAN_EXTERNAL_REF = "DEMO-EXT-2027-01"
DEMO_ENTITY_DESCRIPTION = "سجل تجريبي لأغراض العرض والاختبار المحلي فقط."

ENTITY_SPECS = [
    {
        "code": "DEMO-ENT-01",
        "name_ar": "قسم العمليات التجريبي",
        "name_en": "Demo Operations Department",
        "entity_type": EntityType.DEPARTMENT,
        "last_audit_date": date(2026, 11, 1),
        "impact": Impact.HIGH,
        "likelihood": Likelihood.HIGH,
    },
    {
        "code": "DEMO-ENT-02",
        "name_ar": "قسم تقنية المعلومات التجريبي",
        "name_en": "Demo Information Technology Department",
        "entity_type": EntityType.DEPARTMENT,
        "last_audit_date": date(2025, 12, 20),
        "impact": Impact.HIGH,
        "likelihood": Likelihood.MEDIUM,
    },
    {
        "code": "DEMO-ENT-03",
        "name_ar": "فرع بغداد التجريبي",
        "name_en": "Demo Baghdad Branch",
        "entity_type": EntityType.BRANCH,
        "last_audit_date": date(2025, 12, 22),
        "impact": Impact.MEDIUM,
        "likelihood": Likelihood.MEDIUM,
    },
    {
        "code": "DEMO-ENT-04",
        "name_ar": "وكيل المنطقة الشمالية التجريبي",
        "name_en": "Demo Northern Region Agent",
        "entity_type": EntityType.AGENT,
        "last_audit_date": date(2026, 3, 10),
        "impact": Impact.HIGH,
        "likelihood": Likelihood.HIGH,
    },
    {
        "code": "DEMO-ENT-05",
        "name_ar": "مركز الإصدار التجريبي",
        "name_en": "Demo Issuance Center",
        "entity_type": EntityType.ISSUANCE_CENTER,
        "last_audit_date": date(2026, 5, 20),
        "impact": Impact.MEDIUM,
        "likelihood": Likelihood.MEDIUM,
    },
    {
        "code": "DEMO-ENT-06",
        "name_ar": "نظام المدفوعات التجريبي",
        "name_en": "Demo Payments System",
        "entity_type": EntityType.SYSTEM_APP,
        "last_audit_date": date(2026, 8, 1),
        "impact": Impact.HIGH,
        "likelihood": Likelihood.MEDIUM,
    },
    {
        "code": "DEMO-ENT-07",
        "name_ar": "مقدم خدمة التسويات التجريبي",
        "name_en": "Demo Settlement Service Provider",
        "entity_type": EntityType.SERVICE_PROVIDER,
        "last_audit_date": date(2026, 9, 12),
        "impact": Impact.LOW,
        "likelihood": Likelihood.LOW,
    },
]

PLAN_ITEM_SPECS = [
    {
        "sequence": 1,
        "activity_name": "تدقيق امتثال تجريبي على عمليات الوكيل",
        "quarter": Quarter.Q1,
        "entity": "DEMO-ENT-04",
        "audit_type": AuditType.COMPLIANCE,
        "audit_method": AuditMethod.FIELD_VISIT,
        "reference": "cbi_instructions",
        "planned_hours": 160,
        "objective": "التحقق من التزام الوكيل بضوابط اعرف عميلك وحدود الصلاحيات.",
    },
    {
        "sequence": 2,
        "activity_name": "تدقيق تقني تجريبي على أمن المعلومات",
        "quarter": Quarter.Q2,
        "entity": "DEMO-ENT-02",
        "audit_type": AuditType.TECHNICAL,
        "audit_method": AuditMethod.DESK,
        "reference": "iso_27001",
        "planned_hours": 120,
        "objective": "تقييم ضوابط الوصول وإدارة التغيير وسجلات الأنظمة.",
    },
    {
        "sequence": 3,
        "activity_name": "مراجعة تجريبية لضوابط نظام المدفوعات",
        "quarter": Quarter.Q2,
        "entity": "DEMO-ENT-06",
        "audit_type": AuditType.TECHNICAL,
        "audit_method": AuditMethod.DESK,
        "reference": "pci_dss_cpp",
        "planned_hours": 140,
        "objective": "اختبار ضوابط حماية بيانات البطاقات وفصل بيئات التشغيل.",
    },
    {
        "sequence": 4,
        "activity_name": "تدقيق ميداني تجريبي على الفرع",
        "quarter": Quarter.Q3,
        "entity": "DEMO-ENT-03",
        "audit_type": AuditType.OPERATIONAL,
        "audit_method": AuditMethod.FIELD_VISIT,
        "reference": "iia_standards",
        "planned_hours": 180,
        "objective": "تقييم إجراءات الصندوق والمطابقات اليومية والعهد.",
    },
    {
        "sequence": 5,
        "activity_name": "تدقيق تجريبي على مركز الإصدار",
        "quarter": Quarter.Q4,
        "entity": "DEMO-ENT-05",
        "audit_type": AuditType.COMPLIANCE,
        "audit_method": AuditMethod.FIELD_VISIT,
        "reference": "cbi_payment_regulations",
        "planned_hours": 100,
        "objective": "التحقق من ضوابط إصدار البطاقات وتوثيق العمليات.",
    },
    {
        "sequence": 6,
        "activity_name": "مراجعة تجريبية لعقود مقدمي الخدمة",
        "quarter": Quarter.Q4,
        "entity": "DEMO-ENT-07",
        "audit_type": AuditType.OPERATIONAL,
        "audit_method": AuditMethod.DESK,
        "reference": "iia_standards",
        "planned_hours": 90,
        "objective": "تقييم بنود الخدمة ومؤشرات الأداء وآلية المتابعة.",
    },
]


def days_ago(days, hour=10):
    base = timezone.localtime(timezone.now()).replace(hour=hour, minute=0, second=0, microsecond=0)
    return base - timedelta(days=days)


def days_ahead(days, hour=10):
    base = timezone.localtime(timezone.now()).replace(hour=hour, minute=0, second=0, microsecond=0)
    return base + timedelta(days=days)


class Command(BaseCommand):
    help = (
        "زرع بيانات تجريبية متكاملة (حسابات، عالم تدقيق، خطة 2027، مهام، "
        "أوراق عمل، ملاحظات، ردود، تقارير، تنبيهات) دون حذف أي سجل قائم."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            default="",
            help="كلمة مرور الحسابات التجريبية الجديدة (افتراضياً تُولَّد عشوائياً وتُطبع مرة واحدة).",
        )
        parser.add_argument(
            "--skip-notifications",
            action="store_true",
            help="عدم تشغيل محرك التنبيهات في نهاية الزرع.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        self.today = timezone.localdate()
        self.password = options["password"] or f"Demo!{secrets.token_urlsafe(9)}#7"
        self.created_users = []
        self.existing_users = []
        self.created_counts = {}
        self.skipped = []

        self.stdout.write("== زرع البيانات التجريبية ==")

        required_roles = {"head", "supervisor", "auditor", "viewer", "sysadmin", "auditee"}
        existing_roles = set(
            Role.objects.filter(code__in=required_roles).values_list("code", flat=True)
        )
        if existing_roles != required_roles:
            missing = "، ".join(sorted(required_roles - existing_roles))
            raise CommandError(
                f"الأدوار الأساسية غير مزروعة ({missing}). نفّذ أولاً: "
                "python manage.py seed_roles"
            )

        head = self._ensure_head()
        supervisor = self._ensure_supervisor()
        entities = self._ensure_entities(head)
        self._ensure_assessments(entities, head)

        auditor = self._ensure_user(
            "auditor.demo",
            "auditor",
            "مدقق تجريبي",
            division=Division.FINANCIAL_AUDIT,
        )
        self._ensure_user(
            "viewer.demo",
            "viewer",
            "مطّلع تجريبي",
            division=Division.CONTROL,
        )
        auditee_agent = self._ensure_user(
            "auditee.agent",
            "auditee",
            "عميل تدقيق تجريبي (الوكيل)",
            entity=entities["DEMO-ENT-04"],
        )
        auditee_ops = self._ensure_user(
            "auditee.ops",
            "auditee",
            "عميل تدقيق تجريبي (العمليات)",
            entity=entities["DEMO-ENT-01"],
        )

        plan, items = self._ensure_plan(head, entities)
        eng_completed = self._ensure_completed_engagement(
            supervisor, auditor, auditee_ops, entities
        )
        eng_active = self._ensure_active_engagement(
            supervisor, auditor, auditee_agent, entities, items
        )
        self._ensure_planned_engagement(supervisor, auditor, entities, items)
        self._ensure_cancelled_engagement(supervisor, entities)

        self._ensure_reports(head, supervisor, eng_completed)
        self._ensure_periodic_reviews(auditor, entities, eng_active)
        self._ensure_settings(head)

        if not options["skip_notifications"]:
            created, retried = notifications_scan.run_scan(today=self.today)
            self.created_counts["notifications"] = len(created)
            self.stdout.write(
                self.style.SUCCESS(
                    f"التنبيهات: أُنشئ {len(created)} تنبيهاً، وأُعيد إرسال {retried} بريداً معلّقاً."
                )
            )

        self._print_summary()

    # ------------------------------------------------------------------ الحسابات

    def _ensure_head(self):
        user = (
            User.objects.filter(role__code="head", is_active=True, is_deleted=False)
            .order_by("username")
            .first()
        )
        if user:
            return user
        return self._ensure_user("head.demo", "head", "مدير القسم التجريبي")

    def _ensure_supervisor(self):
        user = (
            User.objects.filter(role__code="supervisor", is_active=True, is_deleted=False)
            .order_by("username")
            .first()
        )
        if user:
            return user
        return self._ensure_user(
            "supervisor.demo",
            "supervisor",
            "مسؤول شعبة تجريبي",
            division=Division.CONTROL,
        )

    def _ensure_user(self, username, role_code, full_name, *, division="", entity=None):
        user = User.objects.filter(username=username).first()
        if user:
            self.existing_users.append(username)
            return user
        role = Role.objects.get(code=role_code)
        user = User.objects.create_user(
            username=username,
            email=f"{username}@alsaqi.iq",
            full_name=full_name,
            password=self.password,
            role=role,
            division=division,
            entity=entity,
        )
        self.created_users.append(username)
        return user

    # -------------------------------------------------------------- عالم التدقيق

    def _ensure_entities(self, head):
        entities = {}
        for spec in ENTITY_SPECS:
            entity, created = AuditableEntity.objects.get_or_create(
                code=spec["code"],
                defaults={
                    "name_ar": spec["name_ar"],
                    "name_en": spec["name_en"],
                    "entity_type": spec["entity_type"],
                    "last_audit_date": spec["last_audit_date"],
                    "description": DEMO_ENTITY_DESCRIPTION,
                    "created_by": head,
                    "updated_by": head,
                },
            )
            entities[spec["code"]] = entity
            if created:
                self._count("entities")
            elif (
                entity.description == DEMO_ENTITY_DESCRIPTION
                and entity.last_audit_date != spec["last_audit_date"]
            ):
                # كيانات العرض وحدها تُحدَّث لتبقى تواريخ «آخر تدقيق» متسقة مع
                # تنبيه اقتراب الموعد؛ لا يُمس أي كيان غير تجريبي.
                entity.last_audit_date = spec["last_audit_date"]
                entity.updated_by = head
                entity.save(update_fields=["last_audit_date", "updated_by", "updated_at"])
        return entities

    def _ensure_assessments(self, entities, head):
        factors = list(
            PriorityFactor.objects.filter(
                code__in=["risk_level", "past_results", "regulatory_changes"]
            )
        )
        for spec in ENTITY_SPECS:
            entity = entities[spec["code"]]
            if entity.risk_assessments.exists():
                self.skipped.append(f"تقييم مخاطر {entity.code}")
                continue
            assessment = RiskAssessment(
                entity=entity,
                assessment_date=date(2026, 11, 15),
                impact=spec["impact"],
                likelihood=spec["likelihood"],
                override_reason="",
                factors_note="تقييم تجريبي مبني على مصفوفة PRD 4.2.",
                created_by=head,
            )
            assessment.save()
            if factors:
                assessment.factors.set(factors)
            assessment.approve(head)
            self._count("risk_assessments")

    # --------------------------------------------------------- الخطة السنوية 2027

    def _ensure_plan(self, head, entities):
        plan = AnnualPlan.objects.filter(year=2027).first()
        if plan is None:
            plan = AnnualPlan.objects.create(
                year=2027,
                title_ar=DEMO_PLAN_TITLE,
                title_en="Annual Internal Audit Plan 2027 (Demo Data)",
                created_by=head,
                updated_by=head,
            )
            self._count("annual_plans")
        elif plan.title_ar != DEMO_PLAN_TITLE:
            raise CommandError(
                "توجد خطة سنوية 2027 غير تجريبية؛ لن يعدّلها الأمر. "
                "غيّر السنة أو احذف الخطة التجريبية يدوياً ثم أعد التنفيذ."
            )

        if plan.status == PlanStatus.DRAFT:
            plan.status = PlanStatus.INTERNALLY_APPROVED
            plan.internal_approved_at = days_ago(10)
            plan.internal_approved_by = head
            plan.updated_by = head
            plan.save()
        if plan.status == PlanStatus.INTERNALLY_APPROVED:
            plan.status = PlanStatus.EFFECTIVE
            plan.external_decision_date = self.today - timedelta(days=5)
            plan.external_decision_ref = DEMO_PLAN_EXTERNAL_REF
            plan.external_decision_recorded_by = head
            plan.external_decision_recorded_at = days_ago(5)
            plan.updated_by = head
            plan.save()

        items = {}
        for spec in PLAN_ITEM_SPECS:
            reference = MandatoryReference.objects.filter(code=spec["reference"]).first()
            if reference is None:
                reference = MandatoryReference.objects.order_by("code").first()
            if reference is None:
                raise CommandError("لا توجد مراجع إلزامية مزروعة؛ نفّذ بيانات التأسيس أولاً.")
            item, created = PlanItem.objects.get_or_create(
                annual_plan=plan,
                sequence=spec["sequence"],
                defaults={
                    "activity_name": spec["activity_name"],
                    "quarter": spec["quarter"],
                    "linked_entity": entities[spec["entity"]],
                    "concerned_departments": "الإدارة المعنية (تجريبي)",
                    "core_processes": "العمليات الجوهرية المرتبطة بالنشاط (تجريبي)",
                    "deliverables": "تقرير تدقيق وملاحظات وتوصيات (تجريبي)",
                    "audit_type": spec["audit_type"],
                    "audit_method": spec["audit_method"],
                    "mandatory_reference": reference,
                    "planned_hours": spec["planned_hours"],
                    "objective": spec["objective"],
                    "created_by": head,
                    "updated_by": head,
                },
            )
            if not created and item.activity_name != spec["activity_name"]:
                raise CommandError(
                    f"بند الخطة 2027/‏{spec['sequence']} موجود بنشاط مختلف: "
                    f"{item.activity_name}"
                )
            items[spec["sequence"]] = item
            if created:
                self._count("plan_items")
        return plan, items

    # ------------------------------------------------------------ مهام التدقيق

    def _ensure_engagement(self, year, sequence, title, defaults):
        engagement = Engagement.objects.filter(
            engagement_year=year, sequence=sequence
        ).first()
        if engagement:
            if engagement.title_ar != title:
                raise CommandError(
                    f"المهمة {year}/{sequence} موجودة بعنوان مختلف: {engagement.title_ar}"
                )
            return engagement, False
        engagement = Engagement(
            engagement_year=year,
            sequence=sequence,
            title_ar=title,
            **defaults,
        )
        engagement.save()
        self._count("engagements")
        return engagement, True

    def _ensure_members(self, engagement, supervisor, auditor):
        members = {}
        for user, role_in_team in [
            (supervisor, EngagementMember.TeamRole.LEAD_SUPERVISOR),
            (auditor, EngagementMember.TeamRole.MEMBER),
        ]:
            member, _ = EngagementMember.objects.get_or_create(
                engagement=engagement,
                user=user,
                defaults={"role_in_team": role_in_team, "assigned_by": supervisor},
            )
            members[user.pk] = member
        return members

    def _ensure_program(self, engagement, supervisor, procedures, approved=False):
        program, created = WorkProgram.objects.get_or_create(
            engagement=engagement,
            defaults={"created_by": supervisor},
        )
        if created:
            self._count("work_programs")
        if program.status == ProgramStatus.DRAFT:
            for index, description in enumerate(procedures, start=1):
                _, procedure_created = WorkProgramProcedure.objects.get_or_create(
                    work_program=program,
                    sequence=index,
                    defaults={"description": description},
                )
                if procedure_created:
                    self._count("work_program_procedures")
            if approved:
                program.status = ProgramStatus.APPROVED
                program.approved_by = supervisor
                program.approved_at = days_ago(50)
                program.save()
        return program

    def _ensure_declarations(self, engagement, members):
        for member in members.values():
            declaration, created = IndependenceDeclaration.objects.get_or_create(
                engagement=engagement,
                member=member,
                defaults={
                    "declaration_text": (
                        "أقرّ بأنني مستقل عن الكيان الخاضع للتدقيق ولا توجد لديّ "
                        "مصلحة مالية أو شخصية تتعارض مع نزاهة العمل (بيانات تجريبية)."
                    ),
                    "no_conflict_confirmed": True,
                    "declared_by": member.user,
                    "declared_at": days_ago(48),
                },
            )
            if created:
                self._count("independence_declarations")

    def _ensure_completed_engagement(self, supervisor, auditor, auditee, entities):
        engagement, created = self._ensure_engagement(
            2026,
            2,
            "تدقيق تشغيلي تجريبي على العمليات النقدية",
            {
                "quarter": Quarter.Q4,
                "is_unscheduled": True,
                "commission_ref": "DEMO-COMM-2026-07",
                "division": Division.CONTROL,
                "title_en": "Demo Operational Audit of Cash Operations",
                "linked_entity": entities["DEMO-ENT-01"],
                "engagement_type": AuditType.OPERATIONAL,
                "audit_method": AuditMethod.FIELD_VISIT,
                "objective": "تقييم ضوابط الصندوق والمطابقات النقدية (بيانات تجريبية).",
                "scope": "العمليات النقدية للربع الرابع 2026 على سبيل العرض.",
                "planned_hours": 120,
                "lead_supervisor": supervisor,
                "created_by": supervisor,
                "updated_by": supervisor,
            },
        )

        members = self._ensure_members(engagement, supervisor, auditor)
        program = self._ensure_program(
            engagement,
            supervisor,
            [
                "مراجعة سياسة الصندوق والصلاحيات المعتمدة.",
                "مطابقة الرصيد الدفتري مع الرصيد الفعلي.",
                "اختبار عينة من إيصالات القبض والصرف.",
                "تقييم إجراءات الحفظ والنقل والتأمين.",
            ],
            approved=True,
        )
        self._ensure_declarations(engagement, members)

        if engagement.status == EngagementStatus.PLANNED:
            engagement.status = EngagementStatus.IN_PROGRESS
            engagement.updated_by = supervisor
            engagement.save()

        if engagement.status not in {
            EngagementStatus.IN_PROGRESS,
            EngagementStatus.UNDER_REVIEW,
            EngagementStatus.REPORTING,
            EngagementStatus.COMPLETED,
        }:
            return engagement

        self._ensure_task(
            engagement,
            "إعداد برنامج العمل التجريبي",
            auditor,
            supervisor,
            self.today - timedelta(days=60),
            TaskStatus.DONE,
            planned_hours=8,
            actual_hours=10,
        )
        self._ensure_task(
            engagement,
            "تنفيذ إجراءات الفحص المستندي",
            auditor,
            supervisor,
            self.today - timedelta(days=45),
            TaskStatus.DONE,
            planned_hours=24,
            actual_hours=26,
        )
        self._ensure_task(
            engagement,
            "زيارة ميدانية تجريبية للصندوق",
            auditor,
            supervisor,
            self.today - timedelta(days=40),
            TaskStatus.DONE,
            planned_hours=12,
            actual_hours=14,
        )
        self._ensure_task(
            engagement,
            "تحديث ملف الأدلة الداعمة",
            auditor,
            supervisor,
            self.today - timedelta(days=35),
            TaskStatus.CANCELLED,
            cancelled_reason="لا ينطبق على النطاق التجريبي المحدود.",
        )

        procedures = list(program.procedures.filter(is_deleted=False).order_by("sequence"))
        paper_one = self._ensure_workpaper(
            procedures[0],
            "ورقة عمل تجريبية — مطابقة الصندوق",
            auditor,
            supervisor,
            WorkpaperStatus.REVIEWED,
            days_ago(38),
        )
        self._ensure_workpaper(
            procedures[1],
            "ورقة عمل تجريبية — اختبار الإيصالات",
            auditor,
            supervisor,
            WorkpaperStatus.REVIEWED,
            days_ago(36),
        )

        finding_one = self._ensure_finding(
            engagement,
            "قصور تجريبي في مطابقة الصندوق اليومية",
            auditor,
            workpaper=paper_one,
            finding_type=FindingType.OPERATING_DEFICIENCY,
            likelihood=FindingLikelihood.LIKELY,
            impact=FindingImpact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.FRAUD_INTEGRITY,
            cause="عدم الالتزام بموعد المطابقة اليومية في بعض الأيام.",
            effect="احتمال عدم اكتشاف فروقات نقدية في الوقت المناسب.",
            statement=(
                "لوحظ تأخر مطابقة الصندوق في عينة تجريبية من الأيام، "
                "دون توثيق سبب التأخير أو اعتماد المعالجة."
            ),
            recommendation_summary="إلزام المطابقة اليومية وتوثيق أي فروق فوراً.",
            recommendations=[
                (
                    "اعتماد جدول مطابقة يومي موقّع",
                    "يُعتمد جدول مطابقة يومي موقّع من مسؤول الصندوق والمراجع المشرف.",
                ),
                (
                    "توثيق فروقات الصندوق",
                    "يُوثَّق أي فرق نقدي مع سببه وإجراء المعالجة والاعتماد.",
                ),
            ],
            approved_by=supervisor,
            approved_at=days_ago(42),
        )
        self._send_and_close(
            finding_one,
            supervisor,
            auditee,
            sent_at=days_ago(40),
            deadline=days_ago(25),
            target_date=self.today + timedelta(days=10),
        )

        finding_two = self._ensure_finding(
            engagement,
            "تكرار تجريبي لقصور توثيق العهدة النقدية",
            auditor,
            workpaper=paper_one,
            finding_type=FindingType.DESIGN_DEFICIENCY,
            likelihood=FindingLikelihood.POSSIBLE,
            impact=FindingImpact.MEDIUM,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.REGULATORY_COMPLIANCE,
            cause="نموذج العهدة لا يتضمن حقلاً إلزامياً لتاريخ التسليم.",
            effect="صعوبة إثبات تسلسل المسؤولية عند تغيير المسؤول.",
            statement=(
                "نموذج العهدة النقدية التجريبي لا يوثّق تاريخ التسليم والاستلام "
                "بشكل إلزامي، ما يضعف تسلسل المسؤولية."
            ),
            recommendation_summary="تحديث نموذج العهدة وإلزام حقول التسليم.",
            recommendations=[
                (
                    "تحديث نموذج العهدة النقدية",
                    "يُحدَّث النموذج ليشمل تاريخ التسليم والاستلام وتوقيع الطرفين.",
                ),
            ],
            approved_by=supervisor,
            approved_at=days_ago(38),
            previous_finding=finding_one,
        )
        self._send_and_close(
            finding_two,
            supervisor,
            auditee,
            sent_at=days_ago(36),
            deadline=days_ago(21),
            target_date=self.today + timedelta(days=15),
        )

        if engagement.status in {
            EngagementStatus.IN_PROGRESS,
            EngagementStatus.UNDER_REVIEW,
            EngagementStatus.REPORTING,
        }:
            for status in (
                EngagementStatus.UNDER_REVIEW,
                EngagementStatus.REPORTING,
                EngagementStatus.COMPLETED,
            ):
                if engagement.status == status:
                    continue
                engagement.status = status
                engagement.updated_by = supervisor
                engagement.save()

        return engagement

    def _ensure_active_engagement(self, supervisor, auditor, auditee, entities, items):
        engagement, created = self._ensure_engagement(
            2027,
            1,
            "تدقيق امتثال تجريبي على عمليات الوكيل",
            {
                "quarter": Quarter.Q1,
                "plan_item": items[1],
                "division": Division.CONTROL,
                "title_en": "Demo Compliance Audit of Agent Operations",
                "linked_entity": entities["DEMO-ENT-04"],
                "engagement_type": AuditType.COMPLIANCE,
                "audit_method": AuditMethod.FIELD_VISIT,
                "objective": "التحقق من التزام الوكيل بضوابط الاعتماد والصلاحيات.",
                "scope": "عمليات الوكيل للربع الأول 2027 (بيانات تجريبية).",
                "planned_hours": 160,
                "lead_supervisor": supervisor,
                "created_by": supervisor,
                "updated_by": supervisor,
            },
        )

        members = self._ensure_members(engagement, supervisor, auditor)
        program = self._ensure_program(
            engagement,
            supervisor,
            [
                "فحص ملفات اعرف عميلك لعينة من الحسابات.",
                "اختبار حدود الصلاحيات والاعتمادات المزدوجة.",
                "مراجعة سجل الشكاوى ومعالجتها.",
            ],
            approved=True,
        )
        self._ensure_declarations(engagement, members)

        if engagement.status == EngagementStatus.PLANNED:
            engagement.status = EngagementStatus.IN_PROGRESS
            engagement.updated_by = supervisor
            engagement.save()

        if engagement.status != EngagementStatus.IN_PROGRESS:
            return engagement

        self._ensure_task(
            engagement,
            "مراجعة سياسات الامتثال التجريبية",
            auditor,
            supervisor,
            self.today - timedelta(days=5),
            TaskStatus.IN_PROGRESS,
            planned_hours=16,
        )
        self._ensure_task(
            engagement,
            "اختبار عينة من العمليات",
            auditor,
            supervisor,
            self.today + timedelta(days=7),
            TaskStatus.ASSIGNED,
            planned_hours=20,
        )
        self._ensure_task(
            engagement,
            "إعداد ورقة العمل الثانية",
            auditor,
            supervisor,
            self.today + timedelta(days=10),
            TaskStatus.BLOCKED,
            planned_hours=12,
            blocked_reason="بانتظار وصول بيانات تجريبية من الوكيل.",
        )

        procedures = list(program.procedures.filter(is_deleted=False).order_by("sequence"))
        self._ensure_workpaper(
            procedures[0],
            "ورقة عمل تجريبية — فحص ملفات الاعتماد",
            auditor,
            supervisor,
            WorkpaperStatus.SUBMITTED_FOR_REVIEW,
            days_ago(2),
        )
        self._ensure_workpaper(
            procedures[1],
            "ورقة عمل تجريبية — اختبار الصلاحيات",
            auditor,
            supervisor,
            WorkpaperStatus.DRAFT,
            None,
        )

        self._ensure_finding(
            engagement,
            "قصور تجريبي في توثيق اعتماد العمليات الحساسة",
            auditor,
            finding_type=FindingType.OPERATING_DEFICIENCY,
            likelihood=FindingLikelihood.CONFIRMED,
            impact=FindingImpact.SEVERE,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="اعتماد بعض العمليات من مستوى واحد بدلاً من مستويين.",
            effect="احتمال تنفيذ عمليات غير مصرّح بها دون كشف.",
            statement=(
                "أظهرت العينة التجريبية أن عمليات حساسة اعتُمدت من مستوى واحد، "
                "خلافاً لمصفوفة الصلاحيات المعتمدة."
            ),
            recommendation_summary="إلزام الاعتماد المزدوج للعمليات الحساسة.",
            recommendations=[
                (
                    "تفعيل الاعتماد المزدوج",
                    "يُفعَّل الاعتماد المزدوج تقنياً للعمليات التي تتجاوز حداً محدداً.",
                ),
                (
                    "مراجعة دورية لمصفوفة الصلاحيات",
                    "تُراجع مصفوفة الصلاحيات دورياً وتُعتمد من الإدارة المختصة.",
                ),
            ],
            approved_by=supervisor,
            approved_at=days_ago(70),
            send=True,
            sent_at=days_ago(68),
            deadline=days_ago(3, hour=12),
        )

        finding_hold = self._ensure_finding(
            engagement,
            "ملاحظة تجريبية من تقرير جهة رقابية مع حجز",
            auditor,
            finding_type=FindingType.DESIGN_DEFICIENCY,
            likelihood=FindingLikelihood.LIKELY,
            impact=FindingImpact.MEDIUM,
            source=Source.REGULATORY_REPORT,
            risk_category=RiskCategory.REGULATORY_COMPLIANCE,
            cause="متطلب رقابي تجريبي لم يُدرج بعد في الإجراءات الداخلية.",
            effect="احتمال ملاحظة رقابية عند المراجعة الخارجية.",
            statement=(
                "ورد في تقرير جهة رقابية تجريبي متطلب لم يُدرج بعد في "
                "الإجراءات الداخلية، مع فرض حجز رقابي حتى المعالجة."
            ),
            recommendation_summary="تحديث الإجراءات الداخلية وإثبات المعالجة.",
            recommendations=[
                (
                    "تحديث الإجراء الداخلي",
                    "يُحدَّث الإجراء الداخلي وفق المتطلب الرقابي ويُعتمد.",
                ),
            ],
            approved_by=supervisor,
            approved_at=days_ago(20),
            send=True,
            sent_at=days_ago(18),
            deadline=days_ahead(2, hour=12),
        )
        # الملاحظة تبقى بحجز رقابي فعّال حتى تُرفع بقرار موثّق.
        if not finding_hold.regulatory_hold:
            finding_hold.regulatory_hold = True
            finding_hold.save(update_fields=["regulatory_hold", "updated_at"])

        finding_responded = self._ensure_finding(
            engagement,
            "ملاحظة تجريبية تم الرد عليها بانتظار مراجعة المدقق",
            auditor,
            finding_type=FindingType.OPERATING_DEFICIENCY,
            likelihood=FindingLikelihood.POSSIBLE,
            impact=FindingImpact.MEDIUM,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.THIRD_PARTIES,
            cause="عدم توثيق تقييم أداء مقدم الخدمة بشكل دوري.",
            effect="استمرار التعامل مع مقدم خدمة دون تقييم موثّق.",
            statement=(
                "لا يوجد تقييم دوري موثّق لأداء أحد مقدمي الخدمة التجريبيين، "
                "رغم تعاقد الوكيل معه في عمليات حساسة."
            ),
            recommendation_summary="اعتماد تقييم دوري موثّق لمقدمي الخدمة.",
            recommendations=[
                (
                    "تقييم دوري لمقدمي الخدمة",
                    "يُعتمد تقييم نصف سنوي لمقدمي الخدمة مع مؤشرات أداء واضحة.",
                ),
            ],
            approved_by=supervisor,
            approved_at=days_ago(12),
            send=True,
            sent_at=days_ago(10),
            deadline=days_ahead(20, hour=12),
        )
        self._respond(finding_responded, auditee)

        return engagement

    def _ensure_planned_engagement(self, supervisor, auditor, entities, items):
        engagement, created = self._ensure_engagement(
            2027,
            2,
            "تدقيق تقني تجريبي على أمن المعلومات",
            {
                "quarter": Quarter.Q2,
                "plan_item": items[2],
                "division": Division.CONTROL,
                "title_en": "Demo Technical Audit of Information Security",
                "linked_entity": entities["DEMO-ENT-02"],
                "engagement_type": AuditType.TECHNICAL,
                "audit_method": AuditMethod.DESK,
                "objective": "تقييم ضوابط الوصول وإدارة التغيير (بيانات تجريبية).",
                "scope": "بيئة الاختبار والأنظمة الداخلية للربع الثاني 2027.",
                "planned_hours": 120,
                "lead_supervisor": supervisor,
                "created_by": supervisor,
                "updated_by": supervisor,
            },
        )
        self._ensure_members(engagement, supervisor, auditor)
        return engagement

    def _ensure_cancelled_engagement(self, supervisor, entities):
        engagement, created = self._ensure_engagement(
            2027,
            3,
            "مهمة تجريبية ملغاة — زيارة ميدانية",
            {
                "quarter": Quarter.Q3,
                "is_unscheduled": True,
                "commission_ref": "DEMO-COMM-2027-02",
                "division": Division.CONTROL,
                "title_en": "Cancelled Demo Field Visit",
                "linked_entity": entities["DEMO-ENT-07"],
                "engagement_type": AuditType.OTHER,
                "audit_method": AuditMethod.DESK,
                "objective": "مهمة تجريبية لعرض حالة الإلغاء في القوائم.",
                "scope": "نطاق تجريبي أُلغي قبل البدء.",
                "planned_hours": 40,
                "lead_supervisor": supervisor,
                "created_by": supervisor,
                "updated_by": supervisor,
            },
        )
        if engagement.status == EngagementStatus.PLANNED:
            engagement.cancelled_reason = "أُلغيت تجريبياً لتغير أولويات الخطة."
            engagement.status = EngagementStatus.CANCELLED
            engagement.updated_by = supervisor
            engagement.save()
        return engagement

    # ------------------------------------------------------- المهام وأوراق العمل

    def _ensure_task(
        self,
        engagement,
        title,
        assignee,
        assigned_by,
        due_date,
        target_status,
        *,
        planned_hours=None,
        actual_hours=None,
        blocked_reason="",
        cancelled_reason="",
    ):
        task, created = Task.objects.get_or_create(
            engagement=engagement,
            title_ar=title,
            defaults={
                "assignee": assignee,
                "assigned_by": assigned_by,
                "due_date": due_date,
                "status": TaskStatus.ASSIGNED,
                "planned_hours": planned_hours,
                "created_by": assigned_by,
                "updated_by": assigned_by,
            },
        )
        if not created:
            return task
        self._count("tasks")
        if target_status == TaskStatus.IN_PROGRESS:
            task.status = TaskStatus.IN_PROGRESS
            task.save()
        elif target_status == TaskStatus.BLOCKED:
            task.blocked_reason = blocked_reason
            task.status = TaskStatus.BLOCKED
            task.save()
        elif target_status == TaskStatus.CANCELLED:
            task.cancelled_reason = cancelled_reason
            task.status = TaskStatus.CANCELLED
            task.save()
        elif target_status == TaskStatus.DONE:
            task.status = TaskStatus.IN_PROGRESS
            task.save()
            task.status = TaskStatus.DONE
            task.actual_hours = actual_hours
            task.save()
        return task

    def _ensure_workpaper(
        self,
        procedure,
        title,
        prepared_by,
        reviewer,
        target_status,
        date_base,
    ):
        workpaper, created = Workpaper.objects.get_or_create(
            procedure=procedure,
            title_ar=title,
            defaults={
                "description": "ورقة عمل تجريبية لأغراض العرض والاختبار المحلي.",
                "prepared_by": prepared_by,
                "created_by": prepared_by,
                "updated_by": prepared_by,
                "status": WorkpaperStatus.DRAFT,
            },
        )
        if not created:
            return workpaper
        self._count("workpapers")
        if target_status in {
            WorkpaperStatus.SUBMITTED_FOR_REVIEW,
            WorkpaperStatus.REVIEWED,
        }:
            workpaper.submitted_at = date_base or days_ago(3)
            workpaper.status = WorkpaperStatus.SUBMITTED_FOR_REVIEW
            workpaper.updated_by = prepared_by
            workpaper.save()
        if target_status == WorkpaperStatus.REVIEWED:
            workpaper.status = WorkpaperStatus.REVIEWED
            workpaper.reviewed_by = reviewer
            workpaper.reviewed_at = (date_base or days_ago(3)) + timedelta(days=1)
            workpaper.review_notes = "رُوجعت تجريبياً واعتُمدت للعرض."
            workpaper.updated_by = reviewer
            workpaper.save()
        return workpaper

    # ------------------------------------------------------ الملاحظات والردود

    def _ensure_finding(
        self,
        engagement,
        title,
        prepared_by,
        *,
        finding_type,
        likelihood,
        impact,
        source,
        risk_category,
        cause,
        effect,
        statement,
        recommendation_summary,
        recommendations,
        approved_by,
        approved_at,
        send=False,
        sent_at=None,
        deadline=None,
        previous_finding=None,
        workpaper=None,
    ):
        finding, created = Finding.objects.get_or_create(
            engagement=engagement,
            title_ar=title,
            defaults={
                "workpaper": workpaper,
                "title_en": "",
                "finding_type": finding_type,
                "likelihood": likelihood,
                "impact": impact,
                "source": source,
                "risk_category": risk_category,
                "cause": cause,
                "effect": effect,
                "statement": statement,
                "recommendation_summary": recommendation_summary,
                "prepared_by": prepared_by,
                "is_repeat": previous_finding is not None,
                "previous_finding": previous_finding,
            },
        )
        if not created:
            return finding
        self._count("findings")
        for title_ar, text_ar in recommendations:
            Recommendation.objects.create(
                finding=finding,
                title_ar=title_ar,
                text_ar=text_ar,
            )
            self._count("recommendations")

        finding.approved_by = approved_by
        finding.approved_at = approved_at
        finding.status = FindingStatus.APPROVED
        finding.save()

        if send:
            self._send(finding, sent_at or days_ago(10), deadline)
        return finding

    def _send(self, finding, sent_at, deadline):
        if finding.status == FindingStatus.APPROVED:
            finding.sent_to_auditee_at = sent_at
            finding.response_deadline = deadline or days_ahead(10)
            finding.status = FindingStatus.SENT_TO_AUDITEE
            finding.save()
        if finding.status == FindingStatus.SENT_TO_AUDITEE:
            finding.status = FindingStatus.AWAITING_RESPONSE
            finding.save()

    def _respond(self, finding, auditee):
        if finding.status != FindingStatus.AWAITING_RESPONSE:
            return None
        response = ManagementResponse.objects.create(
            finding=finding,
            stance=Stance.AGREE,
            processing_plan=(
                "تنفيذ خطة معالجة تجريبية تشمل تحديث الإجراء وإعادة الاختبار "
                "وتوثيق النتيجة في ملف المتابعة."
            ),
            target_date=self.today + timedelta(days=20),
            response_deadline=finding.response_deadline or days_ahead(10),
            submitted_by=auditee,
        )
        self._count("management_responses")
        finding.status = FindingStatus.RESPONDED
        finding.save()
        return response

    def _send_and_close(
        self,
        finding,
        supervisor,
        auditee,
        *,
        sent_at,
        deadline,
        target_date,
    ):
        if finding.status == FindingStatus.APPROVED:
            self._send(finding, sent_at, deadline)
        response = None
        if finding.status == FindingStatus.AWAITING_RESPONSE:
            response = ManagementResponse.objects.create(
                finding=finding,
                stance=Stance.AGREE,
                processing_plan=(
                    "معالجة تجريبية موثّقة: تصحيح الإجراء، تدريب المسؤول، "
                    "ثم إعادة الاختبار وتوثيق النتيجة."
                ),
                target_date=target_date,
                response_deadline=finding.response_deadline or deadline,
                submitted_by=auditee,
            )
            self._count("management_responses")
            finding.status = FindingStatus.RESPONDED
            finding.save()

        if finding.status == FindingStatus.RESPONDED:
            if response is None:
                response = finding.management_responses.filter(is_deleted=False).first()
            if response and response.review_decision is None:
                response.record_review(
                    supervisor,
                    ReviewDecision.ACCEPTED,
                    "قُبل الرد التجريبي واعتُمدت خطة المعالجة.",
                )
            finding.status = FindingStatus.IN_TREATMENT
            finding.save()

        if finding.status == FindingStatus.IN_TREATMENT:
            for recommendation in finding.recommendations.filter(is_deleted=False):
                if not recommendation.followup_rounds.filter(is_deleted=False).exists():
                    FollowupRound.objects.create(
                        recommendation=recommendation,
                        status=FollowupRoundStatus.COMPLETED,
                        progress_notes="نُفِّذ الإجراء التجريبي وتم التحقق منه.",
                        target_date=self.today - timedelta(days=2),
                        created_by=supervisor,
                    )
                    self._count("followup_rounds")
            finding.status = FindingStatus.CLOSED
            finding.save()

    # ------------------------------------------------------------------ التقارير

    def _ensure_report(
        self,
        *,
        report_type,
        period_year,
        report_number,
        created_by,
        engagement=None,
        quarter="",
        month=None,
    ):
        report = PeriodicReport.objects.filter(
            period_year=period_year, report_number=report_number
        ).first()
        if report:
            if report.report_type != report_type:
                raise CommandError(
                    f"رقم التقرير {period_year}/{report_number} مستخدم بنوع مختلف."
                )
            return report
        report = PeriodicReport.objects.create(
            report_type=report_type,
            engagement=engagement,
            period_year=period_year,
            period_quarter=quarter,
            period_month=month,
            report_number=report_number,
            state=ReportState.DRAFT,
            created_by=created_by,
        )
        self._count("reports")
        return report

    def _ensure_reports(self, head, supervisor, engagement):
        report_results = self._ensure_report(
            report_type=ReportType.ENGAGEMENT_RESULTS,
            period_year=2026,
            report_number=1,
            created_by=supervisor,
            engagement=engagement,
            quarter=Quarter.Q4,
        )
        if report_results.state == ReportState.DRAFT:
            report_results.reviewed_by = supervisor
            report_results.state = ReportState.UNDER_REVIEW
            report_results.save()
        if report_results.state == ReportState.UNDER_REVIEW:
            report_results.approved_by = head
            report_results.state = ReportState.APPROVED
            report_results.save()
        if report_results.state == ReportState.APPROVED:
            report_results.issued_at = days_ago(3)
            report_results.state = ReportState.ISSUED
            report_results.save()

        if not report_results.versions.exists():
            version = ReportVersion(
                report=report_results,
                version_no=1,
                created_by=supervisor,
            )
            version.file.save(
                "demo-engagement-results-2-4-2026.txt",
                ContentFile(
                    "تقرير نتائج تدقيق تجريبي\n"
                    "هذا الملف جزء من بيانات العرض المحلية ولا يحتوي بيانات حقيقية.\n"
                ),
                save=False,
            )
            version.save()
            self._count("report_versions")
            ReportDistribution.objects.get_or_create(
                version=version,
                recipient_entity=RecipientEntity.COMPLIANCE,
                distributed_on=self.today - timedelta(days=2),
                defaults={
                    "channel": "البريد الداخلي (بيانات تجريبية)",
                    "created_by": supervisor,
                },
            )
            self._count("report_distributions")

        report_progress = self._ensure_report(
            report_type=ReportType.OPS_PROGRESS,
            period_year=2026,
            report_number=2,
            created_by=supervisor,
            quarter=Quarter.Q4,
        )
        if report_progress.state == ReportState.DRAFT:
            report_progress.reviewed_by = head
            report_progress.state = ReportState.UNDER_REVIEW
            report_progress.save()

        self._ensure_report(
            report_type=ReportType.DEPARTMENT_MONTHLY,
            period_year=2026,
            report_number=3,
            created_by=supervisor,
            month=11,
        )

        ReportTextVersion.objects.get_or_create(
            text_key=TextKey.INTRODUCTION,
            effective_from=date(2026, 1, 1),
            defaults={
                "body": (
                    "مقدمة تجريبية لتقارير قسم الرقابة والتدقيق الداخلي. "
                    "تُستبدل هذه النصوص عند الإطلاق الفعلي."
                ),
                "created_by": head,
            },
        )
        ReportTextVersion.objects.get_or_create(
            text_key=TextKey.CLARIFICATIONS,
            effective_from=date(2026, 1, 1),
            defaults={
                "body": (
                    "إيضاحات تجريبية: البيانات الواردة في هذا التقرير لأغراض العرض "
                    "والاختبار المحلي فقط، وليست بيانات عمل حقيقية."
                ),
                "created_by": head,
            },
        )

    # ----------------------------------------------------- الأعمال الرقابية الدورية

    def _ensure_periodic_reviews(self, auditor, entities, engagement):
        finding = (
            Finding.objects.filter(
                engagement=engagement,
                title_ar="قصور تجريبي في توثيق اعتماد العمليات الحساسة",
            )
            .order_by("created_at")
            .first()
        )
        specs = [
            {
                "transaction_type": TransactionType.LOAN_LAUNCH,
                "entity": "DEMO-ENT-04",
                "transaction_date": date(2026, 11, 3),
                "review_date": date(2026, 11, 5),
                "result": ReviewResult.ACCEPTED,
                "notes": "عينة تجريبية مطابقة للمتطلبات.",
                "finding": None,
            },
            {
                "transaction_type": TransactionType.RECEIPTS,
                "entity": "DEMO-ENT-01",
                "transaction_date": date(2026, 11, 10),
                "review_date": date(2026, 11, 12),
                "result": ReviewResult.RETURNED_FOR_COMPLETION,
                "notes": "أُعيدت عينة تجريبية لاستيفاء توقيع المراجع.",
                "finding": None,
            },
            {
                "transaction_type": TransactionType.BALANCE_RECONCILIATION,
                "entity": "DEMO-ENT-05",
                "transaction_date": date(2026, 11, 15),
                "review_date": date(2026, 11, 16),
                "result": ReviewResult.ACCEPTED,
                "notes": "تسوية تجريبية مكتملة.",
                "finding": None,
            },
            {
                "transaction_type": TransactionType.ACCOUNTING_ENTRIES,
                "entity": "DEMO-ENT-04",
                "transaction_date": date(2026, 11, 20),
                "review_date": date(2026, 11, 22),
                "result": ReviewResult.VIOLATION,
                "notes": "مخالفة تجريبية في توثيق الاعتماد المزدوج.",
                "finding": finding,
            },
            {
                "transaction_type": TransactionType.DELEGATION_LISTS,
                "entity": "DEMO-ENT-03",
                "transaction_date": date(2026, 11, 25),
                "review_date": date(2026, 11, 26),
                "result": ReviewResult.ACCEPTED,
                "notes": "قائمة إيفادات تجريبية مكتملة.",
                "finding": None,
            },
        ]
        for spec in specs:
            review, created = PeriodicReview.objects.get_or_create(
                transaction_type=spec["transaction_type"],
                entity=entities[spec["entity"]],
                transaction_date=spec["transaction_date"],
                review_date=spec["review_date"],
                defaults={
                    "auditor": auditor,
                    "result": spec["result"],
                    "notes": spec["notes"],
                    "finding": spec["finding"],
                    "created_by": auditor,
                },
            )
            if created:
                self._count("periodic_reviews")

    # ------------------------------------------------------------- الإعدادات

    def _ensure_settings(self, head):
        SystemSettings.load()
        for holiday_date, name in [
            (date(2026, 12, 25), "عطلة تجريبية (بيانات العرض)"),
            (date(2027, 1, 1), "عطلة تجريبية (بيانات العرض)"),
            (date(2027, 5, 1), "عطلة تجريبية (بيانات العرض)"),
        ]:
            holiday, created = OfficialHoliday.objects.get_or_create(
                date=holiday_date,
                defaults={"name_ar": name, "created_by": head},
            )
            if created:
                self._count("official_holidays")

    # ------------------------------------------------------------- الملخص

    def _count(self, key):
        self.created_counts[key] = self.created_counts.get(key, 0) + 1

    def _print_summary(self):
        labels = {
            "entities": "كيانات تدقيق",
            "risk_assessments": "تقييمات مخاطر",
            "annual_plans": "خطط سنوية",
            "plan_items": "بنود خطة",
            "engagements": "مهام تدقيق",
            "work_programs": "برامج عمل",
            "work_program_procedures": "إجراءات برنامج",
            "independence_declarations": "إقرارات استقلالية",
            "tasks": "مهام فرعية",
            "workpapers": "أوراق عمل",
            "findings": "ملاحظات",
            "recommendations": "توصيات",
            "management_responses": "ردود إدارية",
            "followup_rounds": "جولات متابعة",
            "reports": "تقارير دورية",
            "report_versions": "إصدارات تقارير",
            "report_distributions": "توزيعات تقارير",
            "periodic_reviews": "سجلات رقابية دورية",
            "official_holidays": "عطل رسمية",
            "notifications": "تنبيهات",
        }
        self.stdout.write("")
        self.stdout.write("== الملخص ==")
        for key, value in self.created_counts.items():
            self.stdout.write(f"- {labels.get(key, key)}: {value}")
        if self.skipped:
            self.stdout.write(
                self.style.WARNING(
                    "تُخطّي سجلات موجودة مسبقاً: " + "، ".join(self.skipped)
                )
            )

        if self.created_users:
            self.stdout.write("")
            self.stdout.write(
                self.style.WARNING(
                    "حسابات تجريبية جديدة بلا MFA (يُطلب تسجيلها عند أول دخول):"
                )
            )
            for username in self.created_users:
                self.stdout.write(f"  - {username} / {self.password}")
            self.stdout.write(
                "  (كلمة المرور هذه مولَّدة لهذه الجلسة فقط؛ غيّرها بعد أول دخول.)"
            )
        if self.existing_users:
            self.stdout.write(
                "الحسابات الموجودة مسبقاً (لم تُعدَّل): " + "، ".join(self.existing_users)
            )
        self.stdout.write(self.style.SUCCESS("اكتمل زرع البيانات التجريبية دون حذف أي سجل."))
