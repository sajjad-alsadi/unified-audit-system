"""باني بيانات اختبارية للواجهة (مصفوفة التغطية G4): أسماء وهمية عامة، لا بيانات حقيقية.

للاختبارات فقط ولا يُشحن كأمر إدارة. الاختيارات العشوائية حتمية بحسب `seed`. يحقق قيود النماذج
(الإنشاء بالحالة المسموحة ثم تحديث الحالة بـ update) كما تفعل اختبارات المشروع.
"""
import hashlib
import random
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.conf import settings
from django.utils import timezone

from tests.base import REPORT_DETAILS, TEST_PASSWORD, enable_mfa, make_user, seed_letter_templates

DEMO_PASSWORD = TEST_PASSWORD

ENTITIES = [
    ("department", "قسم المحاسبة والتسويات"), ("department", "قسم العمليات المصرفية"), ("department", "قسم تقنية المعلومات"),
    ("department", "قسم الامتثال ومكافحة غسل الأموال"), ("branch", "فرع المركز الرئيسي"), ("branch", "فرع الجنوب النموذجي"),
    ("branch", "فرع الشمال النموذجي"), ("office", "مكتب الخدمات الإلكترونية"), ("agent", "وكيل الدفع رقم 12"),
    ("agent", "وكيل الدفع رقم 27"), ("issuance_center", "مركز إصدار البطاقات"), ("system_app", "نظام المدفوعات الأساسي"),
    ("system_app", "بوابة الدفع الإلكتروني"), ("service_provider", "مزوّد خدمة الاتصالات (تجريبي)"),
]
ENGAGEMENT_TITLES = [
    "التسويات اليومية لفرع الجنوب", "ضوابط الوصول للنظام الأساسي", "استمرارية الأعمال وخطة التعافي", "امتثال مكافحة غسل الأموال",
    "عمليات الوكلاء في المحافظات", "إصدار البطاقات المصرفية", "بوابة الدفع الإلكتروني", "إدارة مزوّدي الخدمة",
    "مطابقة الأرصدة مع المصارف", "الصلاحيات المميزة",
]
ENGAGEMENT_STATUSES = ["planned", "in_progress", "in_progress", "in_progress", "under_review", "reporting", "completed", "completed", "cancelled", "in_progress"]
FINDING_TITLES = [
    "غياب مطابقة أرصدة دورية", "ضعف توثيق مراجعة الصلاحيات الدورية للمستخدمين المميزين", "عدم فصل المهام بين الإدخال والاعتماد",
    "تأخر إغلاق حسابات الموظفين المنقولين", "نقص في اختبار خطة استمرارية الأعمال السنوية", "غياب سجل موحّد للشكاوى",
    "تجاوز حد التحمل في معاملات الوكلاء دون موافقة", "قصور في تشفير البيانات أثناء النقل",
]
FINDING_STATUSES = ["draft", "approved", "sent_to_auditee", "awaiting_response", "responded", "in_treatment", "closed"]


def finding_specs(seed, count):
    """مواصفات الملاحظات (دالة نقية حتمية): عنوان ونوع واحتمالية وأثر وحالة."""
    from apps.findings.models import Impact, Likelihood, RiskCategory

    rng = random.Random(seed)
    return [
        {
            "title": FINDING_TITLES[i % len(FINDING_TITLES)] + ("" if i < len(FINDING_TITLES) else f" ({i})"),
            "finding_type": ["design_deficiency", "operating_deficiency"][i % 2],
            "likelihood": rng.choice(list(Likelihood)),
            "impact": rng.choice(list(Impact)),
            "risk_category": rng.choice(list(RiskCategory)),
            "status": rng.choice(FINDING_STATUSES),
            "days_since_approval": rng.randint(5, 90),
            "closure_offset": rng.randint(-30, 40),
        }
        for i in range(count)
    ]


@dataclass
class DemoDataset:
    users: dict = field(default_factory=dict)
    mfa_secrets: dict = field(default_factory=dict)
    entities: list = field(default_factory=list)
    plan: object = None
    draft_plan: object = None  # لصفحة تعديل الخطة (غير المسودة تُحوَّل إلى التفاصيل)
    edit_finding: object = None  # مسودة كاتبها aud1 في مهمة غير مغلقة لصفحتي تعديل الملاحظة والتوصية
    edit_workpaper: object = None  # مسودة مُعِدّها aud1 لصفحة تعديل ورقة العمل
    engagements: list = field(default_factory=list)
    findings: list = field(default_factory=list)
    auditee_entity_findings: list = field(default_factory=list)
    mail: list = field(default_factory=list)  # سجّلها head1؛ أولها مفتوح للتعديل
    past_mail: list = field(default_factory=list)  # من السنة الماضية: مغلق في الأرشيف ثم مفتوح محال متأخر
    letters: list = field(default_factory=list)  # كتب صادرة أعدّها aud1: مسودة مُعادة ثم كتاب قيد الاعتماد
    composed: object = None  # مسودة كتاب عام نصه في النظام، أعدّها aud1
    start_letter: object = None  # مسودة كتاب بدء عُدّل نصها، فتعرض «أعد الملء»
    template_versions: list = field(default_factory=list)  # من قالب واحد: مسودة ثم المفعّلة


def _user(d, username, role, full_name, **extra):
    user = make_user(username, role, **extra)
    user.full_name = full_name
    user.policy_notice_version = settings.POLICY_NOTICE_VERSION
    user.save()
    enable_mfa(user)
    user.refresh_from_db()
    d.users[username] = user
    d.mfa_secrets[username] = user.mfa_secret_plaintext


def build_demo_dataset(seed=7, scale=1):
    from apps.accounts.management.commands.seed_roles import Command as SeedRoles
    from apps.engagements.models import Engagement, EngagementMember, WorkProgram, WorkProgramProcedure, next_sequence
    from apps.findings.models import Finding, FollowupRound, FollowupRoundStatus, Recommendation, RootCauseCategory
    from apps.findings.models import Source
    from apps.findings.models import Status as FindingStatus
    from apps.notifications.models import Notification
    from apps.periodic_review.models import Advance, PeriodicReview, TransactionType
    from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem, PlanStatus
    from apps.tasks.models import Task
    from apps.universe.models import AuditableEntity
    from apps.workpapers.models import Workpaper

    rng = random.Random(seed)
    today, now = timezone.localdate(), timezone.now()
    SeedRoles().handle()
    d = DemoDataset()
    d.entities = [AuditableEntity.objects.create(name_ar=name, entity_type=kind) for kind, name in ENTITIES]
    _user(d, "head1", "head", "مدير القسم (تجريبي)")
    _user(d, "sup1", "supervisor", "مسؤول الشعبة الأول")
    _user(d, "sup2", "supervisor", "مسؤول الشعبة الثاني")
    for i, name in enumerate(["مدقق أول", "مدقق ثانٍ", "مدقق ثالث", "مدقق رابع"], 1):
        _user(d, f"aud{i}", "auditor", name)
    _user(d, "view1", "viewer", "مطّلع (قراءة فقط)")
    _user(d, "sys1", "sysadmin", "مدير التطبيق")
    _user(d, "client1", "auditee", "رئيس قسم المحاسبة (جهة)", entity=d.entities[0])
    _user(d, "client2", "auditee", "رئيس قسم العمليات (جهة)", entity=d.entities[1])
    head, sups = d.users["head1"], [d.users["sup1"], d.users["sup2"]]
    auditors = [d.users[f"aud{i}"] for i in range(1, 5)]

    # الخطة السنوية وبنودها
    d.plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية للتدقيق 2026", created_by=head)
    AnnualPlan.objects.filter(pk=d.plan.pk).update(status=PlanStatus.EFFECTIVE)
    d.plan.refresh_from_db()
    # خطة مسودة لفحص صفحة التعديل: plan_edit يحوّل أي خطة غير مسودة إلى صفحة التفاصيل
    d.draft_plan = AnnualPlan.objects.create(year=2027, title_ar="مسودة الخطة السنوية للتدقيق 2027", created_by=head)
    reference = MandatoryReference.objects.first()
    items = [
        PlanItem.objects.create(
            annual_plan=d.plan, sequence=i, activity_name=f"تدقيق {ENGAGEMENT_TITLES[i - 1]}", quarter=f"q{(i - 1) % 4 + 1}",
            linked_entity=d.entities[i % len(d.entities)], audit_type=["technical", "compliance", "operational", "financial"][i % 4],
            audit_method=["desk", "field_visit"][i % 2], mandatory_reference=reference, planned_hours=40 * i, created_by=head, updated_by=head,
        )
        for i in range(1, 9)
    ]

    # المهام التدقيقية
    for i, status in enumerate(ENGAGEMENT_STATUSES):
        e = Engagement.objects.create(
            engagement_year=2026, sequence=next_sequence(2026), quarter=f"q{i % 4 + 1}", plan_item=items[i % len(items)],
            division=["financial_audit", "control", "settlements_reconciliation", "it_payment_systems"][i % 4],
            title_ar=f"مهمة تدقيق {ENGAGEMENT_TITLES[i]}", linked_entity=d.entities[i % len(d.entities)],
            engagement_type=["technical", "compliance", "operational", "financial"][i % 4], audit_method=["desk", "field_visit"][i % 2],
            planned_hours=80 + i * 20, lead_supervisor=sups[i % 2], created_by=head, updated_by=head,
        )
        Engagement.objects.filter(pk=e.pk).update(status=status)
        e.refresh_from_db()
        d.engagements.append(e)
        for u in rng.sample(auditors, 2):
            EngagementMember.objects.create(engagement=e, user=u)

    # المهام الفرعية (الإنشاء مُسنَدة ثم تحديث الحالة بأسبابها)
    for e in d.engagements:
        members = [m.user for m in e.members.all()]
        for j in range(6 * scale):
            t = Task.objects.create(
                engagement=e, title_ar=f"مراجعة سياسة الوصول — {j + 1}", assignee=rng.choice(members), assigned_by=e.lead_supervisor,
                due_date=today + timedelta(days=rng.randint(-20, 30)),
            )
            status = rng.choice(["assigned", "in_progress", "blocked", "done", "cancelled"])
            extra = {"cancelled_reason": "أُلغيت لانتفاء الحاجة"} if status == "cancelled" else {}
            extra |= {"blocked_reason": "بانتظار بيانات من الجهة"} if status == "blocked" else {}
            extra |= {"actual_hours": 3} if status == "done" else {}
            Task.objects.filter(pk=t.pk).update(status=status, **extra)

    # برامج العمل وأوراقه (تحتاج مهمة غير مكتملة وقت الإنشاء)
    for e in d.engagements[:8]:
        original = e.status
        Engagement.objects.filter(pk=e.pk).update(status="in_progress")
        e.refresh_from_db()
        program = WorkProgram.objects.create(engagement=e, created_by=head)
        for k in range(1, 5):
            procedure = WorkProgramProcedure.objects.create(
                work_program=program, sequence=k,
                description="مراجعة سياسات الوصول والتحقق من اعتمادها من الإدارة العليا وملاءمتها للمتطلبات التنظيمية" if k % 2 else "اختيار عينة من المعاملات واختبار الضوابط المطبقة عليها",
            )
            w = Workpaper.objects.create(procedure=procedure, title_ar=f"ورقة عمل {k}", prepared_by=rng.choice(auditors), created_by=auditors[0], updated_by=auditors[0])
            status = rng.choice(["draft", "submitted_for_review", "reviewed", "returned_for_revision"])
            extra = {"reviewed_by": sups[0], "reviewed_at": now} if status == "reviewed" else {}
            extra |= {"return_reason": "استكمال الأدلة المطلوبة"} if status == "returned_for_revision" else {}
            Workpaper.objects.filter(pk=w.pk).update(status=status, **extra)
        if original == "in_progress" and d.edit_workpaper is None:
            # ورقة عمل مسودة مُعِدّها aud1 (يعدّل المُعِد وحده) في مهمة غير مغلقة، وaud1 عضو فيها ليراها
            EngagementMember.objects.get_or_create(engagement=e, user=d.users["aud1"])
            procedure = WorkProgramProcedure.objects.create(work_program=program, sequence=5, description="ورقة عمل قيد الإعداد لفحص صفحة التعديل")
            d.edit_workpaper = Workpaper.objects.create(procedure=procedure, title_ar="ورقة عمل قيد الإعداد", prepared_by=d.users["aud1"], created_by=d.users["aud1"], updated_by=d.users["aud1"])
        Engagement.objects.filter(pk=e.pk).update(status=original)

    # الملاحظات والتوصيات وجولات المتابعة
    categories = [c for c in RootCauseCategory.objects.all() if c.code != "unclassified"]
    for i, spec in enumerate(finding_specs(seed, 36 * scale)):
        e = d.engagements[i % 7]
        f = Finding.objects.create(
            engagement=e, title_ar=spec["title"], finding_type=spec["finding_type"], likelihood=spec["likelihood"], impact=spec["impact"],
            source=Source.INTERNAL_AUDIT, risk_category=spec["risk_category"], cause="لم تُنفَّذ الإجراءات في موعدها المحدد بسبب غياب المتابعة الدورية.",
            root_cause_category=rng.choice(categories), effect="عدم اكتشاف الفروقات في حينها وتأثير محتمل على دقة السجلات.",
            statement="توجد فروقات غير مُسوَّاة بين السجلات والأرصدة الفعلية.", recommendation_summary="تنفيذ المطابقة دورياً وتوثيقها.", prepared_by=rng.choice(auditors),
        )
        status = FindingStatus(spec["status"])
        update = {"status": status}
        if status != FindingStatus.DRAFT:
            update |= {"approved_at": now - timedelta(days=spec["days_since_approval"]), "approved_by": head, "closure_due_date": today + timedelta(days=spec["closure_offset"])}
        Finding.objects.filter(pk=f.pk).update(**update)
        f.refresh_from_db()
        d.findings.append(f)
        r = Recommendation.objects.create(finding=f, title_ar=f"توصية {i + 1}", text_ar="يُوصى بتنفيذ المطابقة دورياً وتوثيق نتائجها واعتمادها من المسؤول المباشر.")
        if status in (FindingStatus.SENT_TO_AUDITEE, FindingStatus.AWAITING_RESPONSE, FindingStatus.RESPONDED, FindingStatus.IN_TREATMENT):
            FollowupRound.objects.create(recommendation=r, status=rng.choice(list(FollowupRoundStatus)), progress_notes="تم تنفيذ جزء من الإجراءات المطلوبة وتوثيقها.", created_by=rng.choice(auditors))

    # مسودة ملاحظة وتوصية كاتبها aud1 في مهمة غير مغلقة (الباقي موزَّع عشوائياً على الحالات والكتّاب)
    e_edit = next(e for e in d.engagements if e.status == "in_progress")
    EngagementMember.objects.get_or_create(engagement=e_edit, user=d.users["aud1"])
    spec = finding_specs(seed, 1)[0]
    d.edit_finding = Finding.objects.create(
        engagement=e_edit, title_ar="مسودة ملاحظة قيد الإعداد", finding_type=spec["finding_type"], likelihood=spec["likelihood"], impact=spec["impact"],
        source=Source.INTERNAL_AUDIT, risk_category=spec["risk_category"], cause="سبب مسودة قيد الإعداد.", root_cause_category=rng.choice(categories),
        effect="أثر مسودة قيد الإعداد.", statement="نص مسودة قيد الإعداد.", recommendation_summary="توصية مسودة قيد الإعداد.", prepared_by=d.users["aud1"],
    )
    Recommendation.objects.create(finding=d.edit_finding, title_ar="توصية مسودة", text_ar="يُوصى بإكمال التوثيق قبل إرسال الملاحظة للمراجعة.")

    # ردّ إداري (للملاحظات بانتظار الرد فقط) وربط مهمتين بجهة عميل التدقيق الأول
    from apps.responses.models import ManagementResponse

    client = d.users["client1"]
    for f in [x for x in d.findings if x.status == FindingStatus.AWAITING_RESPONSE][:3]:
        ManagementResponse.objects.create(
            finding=f, version=1, stance="agree", processing_plan="تحديث الإجراءات المكتوبة وتدريب الفريق ومتابعة التنفيذ شهرياً.",
            target_date=today + timedelta(days=45), response_deadline=now + timedelta(days=2), submitted_by=client,
        )
    for e in [x for x in d.engagements if x.status == "in_progress" and x.linked_entity_id != d.entities[0].pk][:2]:
        Engagement.objects.filter(pk=e.pk).update(linked_entity=d.entities[0])
    d.auditee_entity_findings = list(Finding.objects.filter(engagement__linked_entity=d.entities[0]).exclude(status=FindingStatus.DRAFT))

    for u in (head, sups[0], auditors[0]):
        for event in ["response_started", "response_overdue", "task_overdue", "critical_finding_alert", "audit_due_approaching"]:
            Notification.objects.create(recipient=u, event_code=event)
    Advance.objects.create(
        number="001", year=today.year, entity=d.entities[0], beneficiary="Demo", purpose="Example",
        amount=100, currency="IQD", paid_on=today, created_by=auditors[0],
    )
    kinds = [t[0] for t in TransactionType.choices]
    for _ in range(30):
        PeriodicReview.objects.create(
            transaction_type=rng.choice(kinds), entity=rng.choice(d.entities), auditor=rng.choice(auditors),
            transaction_date=today - timedelta(days=rng.randint(10, 60)), review_date=today - timedelta(days=rng.randint(0, 9)),
            result=rng.choice(["accepted", "accepted", "returned_for_completion", "violation"]), notes="ملاحظات المراجعة الدورية.", created_by=rng.choice(auditors),
        )
    _extra_modules(d, rng, head, auditors[0], now)
    _mail(d, head)
    return d


def _mail(d, head):
    """سجل البريد: وارد بملف مسجّل (صفه وحده، بلا ملف في التخزين)، ووارد مغلق بلا ملف."""
    from apps.correspondence import incoming
    from apps.correspondence.models import EntryFile
    from apps.correspondence.numbering import set_opening_number, today

    who = {"actor": head, "ip": "127.0.0.1"}
    set_opening_number("incoming", 17, **who)
    common = {
        "party_entity": None, "received_on": today(), "received_via": "paper", "classification": "secret",
        "circulation_scope": "limited_distribution", "no_file_reason": "الأصل الورقي محفوظ في إضبارة الوارد.",
    }
    letters = [
        {"party_type": "central_bank", "their_number": "9/1/245", "their_date": today(), "subject": "طلب كشوفات الربع الثاني مع نسخ من محاضر المطابقة الشهرية"},
        {"party_type": "external", "party_name": "شركة الأمثلة للتدقيق", "subject": "إشعار بموعد زيارة ميدانية"},
    ]
    d.mail = [incoming.register_incoming({**common, **letter}, [], pan_attestation=False, **who) for letter in letters]
    EntryFile.objects.create(
        entry=d.mail[0], role="original", original_filename="scan-sample.pdf", file="correspondence/demo/scan-sample.pdf",
        sha256=hashlib.sha256(b"mail").hexdigest(), size_bytes=482_113, content_type="application/pdf", uploaded_by=head,
    )
    incoming.close_incoming(d.mail[1].pk, "للحفظ والعلم", **who)
    _past_mail(d, head)
    _letters(d, head)
    _templates(d, who)


def _templates(d, who):
    from apps.correspondence import template_versions
    from apps.correspondence.models import LetterTemplate

    seed_letter_templates()
    template = LetterTemplate.objects.get(key="start_scheduled")
    d.template_versions = [template_versions.start_draft(template.pk, **who), template.versions.get(version_no=1)]
    _start_letter(d, who)


def _start_letter(d, who):
    from django.utils import timezone

    from apps.correspondence.models import Entry
    from apps.correspondence.services import create_start_draft
    from apps.engagements.models import Engagement

    engagement = Engagement.objects.filter(status="in_progress").order_by("sequence").first()
    Engagement.objects.filter(pk=engagement.pk).update(started_at=timezone.now())
    d.start_letter = create_start_draft(engagement.pk, **who)
    Entry.objects.filter(pk=d.start_letter.pk).update(body=f"{d.start_letter.body}\nنرجو تسمية من يمثّل القسم أمام الفريق.")
    d.start_letter.refresh_from_db()
    # ومهمة ينقصها كتاب بدئها بلا مسودة
    d.missing_letter = Engagement.objects.filter(status="reporting").order_by("sequence").first()
    Engagement.objects.filter(pk=d.missing_letter.pk).update(started_at=timezone.now())


def _past_mail(d, head):
    """واردان من السنة الماضية صفّين وحدهما، بلا أحداث: الأرقام لا تُمنح لسنة انتهت."""
    from django.utils import timezone

    from apps.correspondence.models import Entry
    from apps.correspondence.numbering import today

    past = date(today().year - 1, 12, 28)
    common = {
        "direction": "incoming", "kind": "incoming", "year": past.year, "dated_on": past, "received_on": past, "received_via": "paper",
        "party_type": "external", "party_name": "شركة الأمثلة للتدقيق", "no_file_reason": "الأصل الورقي محفوظ.", "created_by": head,
    }
    closing = {"status": "closed", "close_reason": "للحفظ والعلم", "closed_by": head, "closed_at": timezone.now()}
    d.past_mail = [
        Entry.objects.create(**common, **closing, number=211, subject="كشوفات الربع الرابع"),
        Entry.objects.create(**common, status="registered", number=212, subject="استفسار عن أرصدة نهاية السنة"),
    ]
    _referred(d.past_mail[1], [d.users["aud1"], head], head)


def _referred(entry, assignees, head):
    """إحالات بمهل انقضت، آخرها القائمة؛ والخدمة لا تقبل مهلة في الماضي."""
    from apps.correspondence.models import Referral
    from apps.correspondence.numbering import today

    for days, assignee in zip((9, 2), assignees):
        entry.current_referral = Referral.objects.create(
            entry=entry, assignee=assignee, division=assignee.division, referred_by=head, due_on=today() - timedelta(days=days),
            instructions="راجع أرصدة نهاية السنة وأعدّ مسودة الرد.",
        )
    entry.status = "referred"
    entry.save()


def _letters(d, head):
    """ثلاثة كتب صادرة صفوفاً وحدها، بلا أحداث ولا تنبيهات. لا كتاب معتمد: رقمه يقفل صفحة رقم الافتتاح."""
    from django.utils import timezone

    from apps.correspondence.models import Entry, EntryFile

    author = d.users["aud1"]
    common = {
        "direction": "outgoing", "kind": "ready", "issuer": 1, "addressee": "فروع الشركة كافة", "signatory": head, "created_by": author,
    }
    d.letters = [
        Entry.objects.create(**common, status="draft", subject="طلب كشوفات الصناديق الفرعية", return_reason="صحّح اسم الجهة المرسل إليها."),
        Entry.objects.create(
            **common, status="pending", subject="إشعار ببدء مهمة تدقيق ميدانية", submitted_by=author, submitted_at=timezone.now(),
        ),
    ]
    for index, letter in enumerate(d.letters):
        letter.participants.create(user=author)
        EntryFile.objects.create(
            entry=letter, role="original", original_filename=f"letter-sample-{index}.pdf", file=f"correspondence/demo/letter-{index}.pdf",
            sha256=hashlib.sha256(f"letter{index}".encode()).hexdigest(), size_bytes=182_113, content_type="application/pdf", uploaded_by=author,
        )
    d.composed = Entry.objects.create(**{
        **common, "kind": "general", "status": "draft", "addressee": "السيد مدير القسم المالي المحترم", "subject": "تهيئة كشوفات الجرد.",
        "body": "نود إعلامكم بأن فريق التدقيق سيزور قسمكم خلال الأسبوع القادم.\nنرجو تهيئة كشوفات الجرد وتسمية من يمثّل القسم.",
    })
    d.composed.participants.create(user=author)


def _extra_modules(d, rng, head, auditor, now):
    """وحدات ثانوية: RCM، التقارير (بلا ملفات)، الاحتفاظ، تحليل المعاملات، العيّنات."""
    from apps.rcm import services as rcm
    from apps.reports.models import PeriodicReport
    from apps.retention.models import DestructionRequest
    from apps.sampling.models import SamplingItem, SamplingRun
    from apps.txn_analysis.models import TxnBatch, TxnRecord

    for title, audit_type in [("قالب ضوابط الوصول المنطقي", "technical"), ("قالب الامتثال لمكافحة غسل الأموال", "compliance"), ("قالب مطابقة الأرصدة اليومية", "financial")]:
        _, version = rcm.create_template(head, title, audit_type, "قالب تجريبي للمعاينة")
        for r in range(1, 4):
            risk = rcm.add_risk(head, version, r, f"خطر {r}: وصول غير مصرّح به إلى بيانات حساسة دون موافقة موثقة")
            for c in range(1, 3):
                rcm.add_control(head, risk, c, f"ضابط {c}: مراجعة دورية للصلاحيات من مالك النظام وتوثيقها")
    for i, report_type in enumerate(["department_monthly", "quarterly", "compliance_semiannual", "engagement_results", "external_event", "ops_progress", "annual_internal_audit"], 1):
        details = REPORT_DETAILS if report_type == "engagement_results" else {}
        PeriodicReport.objects.create(report_type=report_type, period_year=2026, report_number=i, created_by=head, **details)
    done = next((e for e in d.engagements if e.status == "completed"), None)
    if done:
        DestructionRequest.objects.create(engagement=done, engagement_number=done.engagement_number, requested_by=auditor)
    engagement = d.engagements[1]
    batch = TxnBatch.objects.create(engagement=engagement, source_filename="transactions_2026_q2.xlsx", file_sha256=hashlib.sha256(b"batch").hexdigest(), created_by=auditor)
    for i in range(60):
        TxnRecord.objects.create(batch=batch, engagement=engagement, reference=f"TX{100000 + i}", occurred_at=now - timedelta(hours=i * 3), amount=rng.choice([1500, 25000, 480000, 9999999]))
    run = SamplingRun.objects.create(
        engagement=engagement, method="judgmental", population_source="سجل المعاملات الشهري", population_count=1200, sample_size=40,
        community_filename="population.xlsx", community_sha256=hashlib.sha256(b"population").hexdigest(), executed_by=auditor,
    )
    for i in range(40):
        SamplingItem.objects.create(run=run, item_ref=f"TX{200000 + i}", selection_order=i + 1, selection_hash=hashlib.sha256(str(i).encode()).hexdigest())
