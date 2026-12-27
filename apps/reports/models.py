import hashlib
import json
import re
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils.translation import gettext_lazy as _

from apps.core.parsing import normalize_digits
from apps.engagements.models import Engagement, EngagementMember
from apps.planning.models import Quarter


class ReportType(models.TextChoices):
    DEPARTMENT_MONTHLY = "department_monthly", _("التقرير الشهري للقسم")
    QUARTERLY = "quarterly", _("التقرير الفصلي")
    COMPLIANCE_SEMIANNUAL = "compliance_semiannual", _("متطلبات تقارير الامتثال (نصف سنوي)")
    ENGAGEMENT_RESULTS = "engagement_results", _("تقرير نتائج تدقيق الأعمال")
    EXTERNAL_EVENT = "external_event", _("المشاركة في حدث خارجي")
    OPS_PROGRESS = "ops_progress", _("تقرير سير تنفيذ أنشطة التدقيق")
    OPS_FOLLOWUP = "ops_followup", _("تقرير متابعة إغلاق الملاحظات")
    OPS_CRITICAL = "ops_critical", _("تقرير خاص عند ظهور ملاحظات جوهرية أو مخاطر عالية")
    ROLE_EXCHANGE = "role_exchange", _("تقرير تبادل الأدوار")
    ANNUAL_INTERNAL_AUDIT = "annual_internal_audit", _("التقرير السنوي للتدقيق الداخلي")
    MANAGEMENT_PACK = "management_pack", _("حزمة التقرير الإداري")


class ReportState(models.TextChoices):
    DRAFT = "draft", _("مسودة")
    UNDER_REVIEW = "under_review", _("قيد مراجعة الشعبة")
    APPROVED = "approved", _("معتمد")
    ISSUED = "issued", _("صادر")
    CORRECTED = "corrected", _("مُصحَّح")


# كتابة الرأي المهني السنوي واعتماده قبل اعتماد تقريره فقط (D-08)
OPINION_STATES = {ReportState.DRAFT, ReportState.UNDER_REVIEW}
# وفترة تقرير نتائج التدقيق واجتماع مناقشته، إلا اجتماع ما اعتُمد قبل إضافتهما (`approved_without_period`)
DETAILS_STATES = {ReportState.DRAFT, ReportState.UNDER_REVIEW}
PERIOD_FIELDS = ("covers_from", "covers_to")
MEETING_FIELDS = ("discussion_held_on", "discussion_attendees")

STATE_TRANSITIONS = {
    ReportState.DRAFT: {ReportState.UNDER_REVIEW},
    ReportState.UNDER_REVIEW: {ReportState.DRAFT, ReportState.APPROVED},
    ReportState.APPROVED: {ReportState.ISSUED},
    ReportState.ISSUED: {ReportState.CORRECTED},
    ReportState.CORRECTED: set(),
}


class RecipientEntity(models.TextChoices):
    DELEGATED_MANAGER = "delegated_manager", _("المدير المفوَّض")
    COMPLIANCE = "compliance", _("قسم الامتثال")
    RISK_MANAGEMENT = "risk_management", _("إدارة المخاطر")
    INTERNAL_AUDIT_HEAD = "internal_audit_head", _("رئيس التدقيق الداخلي")
    OTHER = "other", _("جهة أخرى")


class TextKey(models.TextChoices):
    INTRODUCTION = "introduction", _("المقدمة")
    CLARIFICATIONS = "clarifications", _("الإيضاحات")


class ImportState(models.TextChoices):
    PREVIEWED = "previewed", _("تمت المعاينة")
    COMMITTED = "committed", _("تم الالتزام")
    REJECTED = "rejected", _("مرفوض")


def version_upload_path(instance, filename):
    return f"reports/versions/{instance.report_id}/{uuid.uuid4().hex}/{filename}"


def import_upload_path(instance, filename):
    return f"reports/imports/{uuid.uuid4().hex}/{filename}"


def _team_members(engagement_ids):
    """{المهمة: أعضاء فريقها بترتيب إسنادهم}. والمشرف ليس منهم لأنه المراجع."""
    team = EngagementMember.objects.filter(engagement_id__in=engagement_ids, role_in_team=EngagementMember.TeamRole.MEMBER)
    members = {}
    for member in team.select_related("user").order_by("assigned_at", "id"):
        members.setdefault(member.engagement_id, []).append(member.user)
    return members


def printed_preparers_of(reports):
    """{معرّف التقرير: `printed_preparers` له} باستعلامين مهما كثرت التقارير، إن حُمّل منشئوها معها."""
    team = _team_members({report.engagement_id for report in reports if report.state == ReportState.DRAFT})
    sent = [report.pk for report in reports if report.state != ReportState.DRAFT]
    rows = ReportPreparer.objects.filter(report__in=sent, position__isnull=False)
    recorded = {}
    for row in rows.select_related("user").order_by("position"):
        recorded.setdefault(row.report_id, []).append(row.user)
    return {
        report.pk: report._with_creator(team.get(report.engagement_id, []))
        if report.state == ReportState.DRAFT
        else recorded.get(report.pk) or [report.created_by]  # تقرير تجاوز المراجعة قبل حفظ مُعدّيه
        for report in reports
    }


# قالب طباعة تقرير نتائج التدقيق، يثبت باعتماده (docs/specs/correspondence.md §12.3): القديم لما اعتُمد قبل 0.28.0
LEGACY_TEMPLATE, FORM_TEMPLATE = "legacy", "v2"


class PeriodicReportQuerySet(models.QuerySet):
    def matching_number(self, query):
        """ما يعرض رقماً يوافق `query`: 4/1/40 أو 40 أو 4-1-40-2026 كما في اسم الملف، أو 2026/3 لما لا رقم رسمياً له، أو السنة."""
        query = re.sub(r"\s+", "", normalize_digits(query))
        unnumbered = models.Q(official_reference="")
        if re.fullmatch(r"[0-9]/[0-9]/[0-9]{1,9}", query):
            return self.filter(official_reference=query)
        if match := re.fullmatch(r"([0-9]-[0-9]-[0-9]{1,9})-([0-9]{4})(-v[0-9]{1,9})?", query):
            return self.filter(official_reference=match[1].replace("-", "/"), official_dated_on__year=int(match[2]))
        if match := re.fullmatch(r"([0-9]{4})/([0-9]{1,9})", query):
            return self.filter(unnumbered, period_year=int(match[1]), report_number=int(match[2]))
        if re.fullmatch(r"[0-9]{1,9}", query):
            return self.filter(
                models.Q(period_year=int(query))
                | models.Q(official_reference__endswith=f"/{query}")
                | (unnumbered & models.Q(report_number=int(query)))
            )
        return self.none()

    def issued_results(self):
        """تقارير نتائج التدقيق الصادرة، ومنها المصحَّح."""
        return self.filter(report_type=ReportType.ENGAGEMENT_RESULTS, state__in=[ReportState.ISSUED, ReportState.CORRECTED])

    def by_issue(self):
        """من الأسبق إصداراً، وترتيب المتزامنين ثابت."""
        return self.order_by(models.F("issued_at").asc(nulls_last=True), "pk")


class PeriodicReport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report_type = models.CharField(max_length=32, choices=ReportType.choices)
    engagement = models.ForeignKey(
        Engagement,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reports",
    )
    period_year = models.PositiveSmallIntegerField()
    period_quarter = models.CharField(
        max_length=8,
        choices=Quarter.choices,
        blank=True,
    )
    period_month = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(12)],
    )
    report_number = models.PositiveIntegerField()
    state = models.CharField(
        max_length=16,
        choices=ReportState.choices,
        default=ReportState.DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="reports_created",
    )
    # صاحب آخر إرسال للمراجعة، ولا يراجعه (PRD 9.3)؛ فارغ لما أُرسل قبل إضافته، فيبقى على قاعدة المُعِدّ وحدها
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        editable=False,
        on_delete=models.PROTECT,
        related_name="reports_submitted",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reports_reviewed",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reports_approved",
    )
    # يُكتب عند الاعتماد مرة واحدة وينتقل إلى قيد السجل؛ فارغ لما اعتُمد قبل إضافته
    approved_at = models.DateTimeField(null=True, blank=True, editable=False)
    issued_at = models.DateTimeField(null=True, blank=True)
    # الرقم الرسمي من سجل الصادر وتاريخه عند الإصدار (س4.4، D5)، ورمز المُصدِر من صفة المعتمد عند الاعتماد:
    # 1 لمدير القسم و2 لمعاونه. يُكتب كل منها مرة واحدة ولا يدخل اللقطة المجمّدة.
    official_reference = models.CharField(max_length=32, blank=True, editable=False)
    official_dated_on = models.DateField(null=True, blank=True, editable=False)
    approved_issuer = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)
    # لقطة المحتوى المعتمد (م-36): تُجمَّد عند الاعتماد ويُصدر منها، لا من البيانات الحية.
    approved_content = models.JSONField(null=True, blank=True, editable=False)
    approved_content_sha256 = models.CharField(max_length=64, blank=True, editable=False)
    # فارغ لما لم يُعتمد ولغير تقرير نتائج التدقيق
    template_family = models.CharField(max_length=16, blank=True, editable=False)
    # لتقرير نتائج التدقيق وحده: ما يغطيه التقرير، والاجتماع الذي يقرر نص الإيضاحات انعقاده (PRD 4.8).
    # الاجتماع خارج اللقطة، وحضوره أسماء أشخاص: لا يُطبع ولا يُسجَّل، ويراه من يقرره `actions.may_see_attendees`.
    covers_from = models.DateField(null=True, blank=True)
    covers_to = models.DateField(null=True, blank=True)
    discussion_held_on = models.DateField(null=True, blank=True)
    discussion_attendees = models.TextField(blank=True, max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = PeriodicReportQuerySet.as_manager()

    class Meta:
        ordering = ["-period_year", "-report_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["period_year", "report_number"],
                name="uniq_report_number_per_year",
            ),
            models.CheckConstraint(
                condition=models.Q(approved_issuer__isnull=True) | models.Q(approved_issuer__in=(1, 2)),
                name="report_approved_issuer_is_known",
            ),
            models.CheckConstraint(
                condition=models.Q(official_reference="", official_dated_on__isnull=True)
                | (
                    ~models.Q(official_reference="")
                    & models.Q(official_dated_on__isnull=False, approved_issuer__isnull=False)
                ),
                name="report_reference_has_date_and_issuer",
            ),
            models.CheckConstraint(
                condition=models.Q(covers_from__isnull=True, covers_to__isnull=True)
                | models.Q(covers_from__isnull=False, covers_to__isnull=False, covers_from__lte=models.F("covers_to")),
                name="report_period_is_whole_and_ordered",
            ),
            models.CheckConstraint(
                condition=models.Q(template_family__in=("", LEGACY_TEMPLATE, FORM_TEMPLATE)),
                name="report_template_family_is_known",
            ),
        ]
        indexes = [
            models.Index(fields=["report_type", "period_year"]),
            models.Index(fields=["state", "period_year"]),
        ]

    def __str__(self):
        return f"{self.get_report_type_display()} — {self.number_label}"

    def clean(self):
        if self.report_type == ReportType.ENGAGEMENT_RESULTS and self.engagement_id is None:
            raise ValidationError(_("تقرير نتائج تدقيق الأعمال يتطلب ربط مهمة تدقيق."))
        self._check_segregation_of_duties()

    def _check_segregation_of_duties(self, target_state=None):
        """فصل المهام في دورة التقرير (PRD 9.3): المراجع ≠ المُعِدّ وغير المُرسِل، والمعتمد ≠ المُعِدّ وغير المراجع.

        يُفحص عند الانتقال إلى الحالة المعنية (target_state) أو كلما كانت الحقول مضبوطة (clean)،
        فلا تتأثر سجلات تاريخية سبقت القيد عند انتقالات لاحقة لا تمسّ المراجعة أو الاعتماد.
        """
        check_review = target_state in (None, ReportState.UNDER_REVIEW)
        check_approval = target_state in (None, ReportState.APPROVED)
        if check_review and (problem := self.reviewer_problem(self.reviewed_by_id)):
            raise ValidationError(problem)
        if check_approval and (problem := self.approver_problem(self.approved_by_id)):
            raise ValidationError(problem)

    def team_preparers(self):
        """مُعدّوه من فريق المهمة الآن بترتيب طباعتهم: الأعضاء بترتيب إسنادهم، ويسبقهم منشئه إن لم يكن منهم."""
        return self._with_creator(_team_members([self.engagement_id]).get(self.engagement_id, []))

    def _with_creator(self, members):
        return members if self.created_by in members else [self.created_by, *members]

    def printed_preparers(self):
        """من يُطبع اسمه تحت «إعداد»: فريق المهمة الآن للمسودة، والمثبَّتون عند آخر إرسال لغيرها."""
        return printed_preparers_of([self])[self.pk]

    def preparer_ids(self):
        """الممنوعون من مراجعته واعتماده: منشئه وكل من سُجّل مُعِدّاً له ولو خرج من الفريق."""
        return {self.created_by_id, *self.preparers.values_list("user_id", flat=True)}

    def _write_preparers(self):
        self.preparers.update(position=None)
        for position, user in enumerate(self.team_preparers(), start=1):
            self.preparers.update_or_create(user=user, defaults={"position": position})

    def reviewer_problem(self, user_id):
        """لماذا لا يراجعه صاحب هذا المعرّف، أو None."""
        if user_id is not None and user_id in self.preparer_ids():
            return _("مراجع التقرير يجب أن يختلف عن مُعِدّه (فصل المهام).")
        if user_id is not None and user_id == self.submitted_by_id:
            return _("مراجع التقرير يجب أن يختلف عمّن أرسله للمراجعة (فصل المهام).")
        return None

    def approver_problem(self, user_id):
        """لماذا لا يعتمده صاحب هذا المعرّف، أو None."""
        if user_id is not None and (user_id == self.reviewed_by_id or user_id in self.preparer_ids()):
            return _("معتمد التقرير يجب أن يختلف عن مُعِدّه وعن مراجعه (فصل المهام).")
        return None

    def review_missing(self):
        """ما يمنع اعتماده من أي أحد قبل مراجعته، أو None."""
        return _("لا يُعتمد التقرير قبل إتمام مراجعة الشعبة.") if self.reviewed_by_id is None else None

    def opinion_missing(self):
        """ما يمنع اعتماد التقرير السنوي قبل اعتماد رأيه المهني، أو None."""
        if self.report_type != ReportType.ANNUAL_INTERNAL_AUDIT:
            return None
        approved = AnnualAuditOpinion.objects.filter(report=self, approved_at__isnull=False).exclude(body="")
        return None if approved.exists() else _("لا يُعتمد التقرير السنوي دون رأي مهني مكتمل ومعتمد.")

    def period_missing(self):
        """ما يمنع إرسال تقرير نتائج التدقيق ومراجعته واعتماده قبل إدخال فترته، أو None."""
        if self.report_type != ReportType.ENGAGEMENT_RESULTS or self.covers_from is not None:
            return None
        return _(
            "تنقص فترة التقرير (من وإلى)، وهي لازمة قبل إرساله ومراجعته واعتماده. "
            "يستطيع إدخالها عضو في فريق المهمة يُعِدّ التقارير، كالمدقق، ويُسند الأعضاء من صفحة المهمة."
        )

    def meeting_missing(self):
        """ما يمنع اعتماد تقرير نتائج التدقيق وإصداره قبل تسجيل اجتماع مناقشته، أو None: نص الإيضاحات يقرر انعقاده."""
        recorded = self.discussion_held_on is not None and self.discussion_attendees.strip()
        if self.report_type != ReportType.ENGAGEMENT_RESULTS or recorded:
            return None
        return _("ينقص تاريخ اجتماع مناقشة الملاحظات وحضوره، وهما لازمان قبل اعتماد التقرير وإصداره.")

    @property
    def approved_without_period(self):
        """اعتُمد قبل الترقية ولم يصدر: لا اعتماد بعدها بلا فترة، ولا تُضاف فترة لمعتمد، فغيابها يميّزه ولو سُجّل اجتماعه."""
        return (
            self.report_type == ReportType.ENGAGEMENT_RESULTS
            and self.state == ReportState.APPROVED
            and self.covers_from is None
        )

    def details_fingerprint(self):
        """بصمة الفترة والاجتماع: يرسلها نموذجهما ليُعرف أنه لم يُفتح قبل تعديل أحدث. لا تُرسل إلا لمن يرى الأسماء."""
        values = [str(getattr(self, field) or "") for field in (*PERIOD_FIELDS, *MEETING_FIELDS)]
        return hashlib.sha256(json.dumps(values).encode()).hexdigest()

    def _check_details(self, old):
        """الفترة تثبت بالاعتماد، والاجتماع معها؛ إلا اجتماع ما اعتُمد قبل إضافتهما، فحتى إصداره."""
        if old["state"] in DETAILS_STATES:
            return
        legacy = old["state"] == ReportState.APPROVED and old["covers_from"] is None
        fixed = PERIOD_FIELDS if legacy else (*PERIOD_FIELDS, *MEETING_FIELDS)
        if any(getattr(self, field) != old[field] for field in fixed):
            raise ValidationError(_("فترة التقرير واجتماع مناقشته لا يُعدَّلان بعد اعتماده."))

    def opinion_closed(self):
        """ما يمنع كتابة رأيه المهني أو اعتماده بعد اعتماد التقرير، أو None."""
        return None if self.state in OPINION_STATES else _("لا يُكتب الرأي المهني ولا يُعتمد بعد اعتماد التقرير.")

    def _check_official_number(self, old):
        """مرة واحدة لكلٍّ: الرقم وتاريخه عند الإصدار، ووقت الاعتماد عنده، ورمز المُصدِر عنده أو عند إصدار ما اعتُمد قبله."""
        issuing = old["state"] == ReportState.APPROVED and self.state == ReportState.ISSUED
        approving = old["state"] == ReportState.UNDER_REVIEW and self.state == ReportState.APPROVED
        for field, may_write in (
            ("official_reference", issuing),
            ("official_dated_on", issuing),
            ("approved_issuer", issuing or approving),
            ("approved_at", approving),
        ):
            if getattr(self, field) != old[field] and (old[field] or not may_write):
                raise ValidationError(_("رقم التقرير الرسمي وتاريخه ورمز مُصدِره ووقت اعتماده تُكتب مرة واحدة ولا تُعدَّل."))

    def _check_template_family(self, old):
        """يُكتب باعتماده بالقالب الجديد وحده، ثم لا يتغير: التصحيح يُطبع بما صدر به الأصل."""
        approving = old["state"] == ReportState.UNDER_REVIEW and self.state == ReportState.APPROVED
        chosen = approving and not old["template_family"] and self.template_family == FORM_TEMPLATE
        if self.template_family != old["template_family"] and not chosen:
            raise ValidationError(_("قالب طباعة التقرير يثبت عند اعتماده ولا يُعدَّل."))

    def _require_submitter(self, update_fields=None):
        """الحفظ الجزئي يكتب الحالة ومُرسِلها معاً، وإلا بقي أحدهما في الذاكرة وحدها."""
        stored = update_fields is None or (
            "state" in update_fields and not {"submitted_by", "submitted_by_id"}.isdisjoint(update_fields)
        )
        if self.submitted_by_id is None or not stored:
            raise ValidationError(_("لا يُرسل التقرير للمراجعة دون تسجيل من أرسله."))

    def _check_submitter(self, old, update_fields):
        """المُرسِل يُكتب مع إرسال المسودة للمراجعة وحده، ولا إرسال بلا مُرسِل."""
        submitting = old["state"] == ReportState.DRAFT and self.state == ReportState.UNDER_REVIEW
        if submitting:
            self._require_submitter(update_fields)
            self._write_preparers()  # قبل فحص فصل المهام، فيشمل من صار مُعِدّاً بهذا الإرسال
        if not submitting and self.submitted_by_id != old["submitted_by_id"]:
            raise ValidationError(_("مُرسِل التقرير يُكتب مع إرساله للمراجعة وحده ولا يُعدَّل."))

    @transaction.atomic
    def save(self, *args, **kwargs):
        created_under_review = self._state.adding and self.state == ReportState.UNDER_REVIEW
        if self._state.adding and (self.official_reference or self.official_dated_on):
            raise ValidationError(_("لا يأخذ التقرير رقمه الرسمي إلا عند إصداره."))
        if self._state.adding and self.template_family:
            raise ValidationError(_("قالب طباعة التقرير يثبت عند اعتماده ولا يُعدَّل."))
        if created_under_review:
            self._require_submitter()
        if not self._state.adding:
            old = (
                type(self)
                .objects.filter(pk=self.pk)
                .values(
                    "state",
                    "submitted_by_id",
                    "reviewed_by_id",
                    "approved_content",
                    "approved_content_sha256",
                    "official_reference",
                    "official_dated_on",
                    "approved_issuer",
                    "approved_at",
                    "template_family",
                    *PERIOD_FIELDS,
                    *MEETING_FIELDS,
                )
                .first()
            )
            old_state = old["state"] if old else None
            if old is not None:
                self._check_official_number(old)
                self._check_submitter(old, kwargs.get("update_fields"))
                self._check_details(old)
                self._check_template_family(old)
            if old is not None and old["approved_content"] is not None and (
                old["approved_content"] != self.approved_content
                or old["approved_content_sha256"] != self.approved_content_sha256
            ):
                # اللقطة المعتمدة تُكتب مرة واحدة (م-36).
                raise ValidationError(_("محتوى التقرير المعتمد مُجمَّد ولا يقبل التعديل بعد الاعتماد."))
            if (
                old is not None
                and self.reviewed_by_id is not None
                and old["reviewed_by_id"] != self.reviewed_by_id
            ):
                # المراجعة خطوة مستقلة (ن-11): المراجع ≠ المُعِدّ ولو لم تتغير الحالة.
                self._check_segregation_of_duties(target_state=ReportState.UNDER_REVIEW)
            if old_state is not None and old_state != self.state:
                if self.state not in STATE_TRANSITIONS.get(old_state, set()):
                    raise ValidationError(_("انتقال حالة التقرير غير مسموح وفق المسار المعتمد."))
                if self.state in (ReportState.UNDER_REVIEW, ReportState.APPROVED):
                    self._check_segregation_of_duties(target_state=self.state)
                if self.state == ReportState.APPROVED and (
                    problem := self.review_missing() or self.opinion_missing() or self.period_missing() or self.meeting_missing()
                ):
                    raise ValidationError(problem)
                if self.state == ReportState.ISSUED and (problem := self.meeting_missing()):
                    raise ValidationError(problem)
        super().save(*args, **kwargs)
        if created_under_review:
            self._write_preparers()

    @property
    def is_issued(self):
        return self.state in {ReportState.ISSUED, ReportState.CORRECTED}

    @property
    def display_number(self):
        """الرقم الرسمي، وإلا رقم ما صدر قبل السجل، وإلا الرقم الداخلي لما لم يصدر."""
        return self.official_reference or f"{self.period_year}/{self.report_number}"

    @property
    def has_internal_number(self):
        """هل المعروض رقم داخلي لم يحلّ محله رقم رسمي بعد؟"""
        return not self.official_reference and not self.is_issued

    @property
    def number_label(self):
        """الرقم نصاً حيث لا وسم HTML (تنبيه أو بريد أو عنوان): الرسمي بتاريخه، والداخلي بوسمه."""
        if self.has_internal_number:
            return f"{_('رقم داخلي')} {self.display_number}"
        if self.official_dated_on:
            return f"{self.display_number} · {self.official_dated_on:%Y/%m/%d}"
        return self.display_number

    def version_filename(self, version_no):
        """اسم ملف النسخة الرسمية: 4-1-40-2026.pdf ثم 4-1-40-2026-v2.pdf، والاسم السابق لما صدر قبل السجل."""
        if not self.official_reference:
            return f"report_{self.period_year}_{self.report_number}_v{version_no}.pdf"
        suffix = f"-v{version_no}" if version_no > 1 else ""
        return f"{self.official_reference.replace('/', '-')}-{self.official_dated_on.year}{suffix}.pdf"

    @property
    def engagement_ref(self):
        if self.engagement_id is None:
            return "—"
        quarter = self.engagement.quarter.upper() if self.engagement.quarter else "—"
        return f"{self.engagement.engagement_number}-{quarter}-{self.engagement.engagement_year}"


class PreparerQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(_("مُعدّو التقرير لا يُحذفون من سجله: عليه يقوم منعهم من مراجعته واعتماده."))

    def update(self, **values):
        if set(values) != {"position"}:
            raise ValidationError(_("لا يتغير في سجل مُعدّي التقرير إلا ترتيب طباعتهم."))
        return super().update(**values)


class ReportPreparer(models.Model):
    """من أعدّ التقرير، يُكتب عند كل إرسال للمراجعة. لا يُحذف صف: من خرج من الفريق يبقى ممنوعاً من مراجعته واعتماده."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report = models.ForeignKey(PeriodicReport, on_delete=models.PROTECT, related_name="preparers")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    # ترتيب اسمه في المطبوع عند آخر إرسال؛ فارغ لمن أعدّه في إرسال سابق وحده، فلا يُطبع
    position = models.PositiveSmallIntegerField(null=True, blank=True)

    objects = PreparerQuerySet.as_manager()

    class Meta:
        ordering = ["report", "position"]
        constraints = [
            models.UniqueConstraint(fields=["report", "user"], name="uniq_report_preparer"),
        ]

    def __str__(self):
        return f"{self.report_id} — {self.user_id}"

    def save(self, *args, **kwargs):
        same = type(self).objects.filter(pk=self.pk, report_id=self.report_id, user_id=self.user_id)
        if not self._state.adding and not same.exists():
            raise ValidationError(_("لا يتغير في سجل مُعدّي التقرير إلا ترتيب طباعتهم."))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("مُعدّو التقرير لا يُحذفون من سجله: عليه يقوم منعهم من مراجعته واعتماده."))


class VersionQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(
            _("إصدارات التقارير الرسمية append-only — لا حذف نهائي.")
        )


class ReportVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report = models.ForeignKey(
        PeriodicReport,
        on_delete=models.PROTECT,
        related_name="versions",
    )
    version_no = models.PositiveIntegerField(default=1)
    file = models.FileField(upload_to=version_upload_path, max_length=500)
    sha256 = models.CharField(max_length=64, blank=True)
    # بصمة لقطة المحتوى الذي وُلِّد منه الملف، وسبب التصحيح للنسخ المصحِّحة (م-36).
    content_sha256 = models.CharField(max_length=64, blank=True)
    correction_reason = models.TextField(blank=True)
    is_watermarked = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="report_versions_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["report", "version_no"],
                name="uniq_version_no_per_report",
            ),
        ]

    objects = VersionQuerySet.as_manager()

    def __str__(self):
        return f"{self.report} — إصدار {self.version_no}"

    def save(self, *args, **kwargs):
        if self._state.adding:
            if not self.sha256:
                digest = hashlib.sha256()
                for chunk in self.file.chunks():
                    digest.update(chunk)
                self.sha256 = digest.hexdigest()
                self.file.seek(0)
            super().save(*args, **kwargs)
            return
        old = ReportVersion.objects.get(pk=self.pk)
        if old.sha256 and self.sha256 != old.sha256:
            raise ValidationError(
                _("بصمة نسخة التقرير غير قابلة للتعديل بعد الحفظ (سلامة السجل الرسمي).")
            )
        if self.file != old.file:
            raise ValidationError(
                _("ملف نسخة التقرير غير قابل للاستبدال بعد الحفظ؛ أنشئ نسخة جديدة.")
            )
        if (
            old.version_no != self.version_no
            or old.report_id != self.report_id
            or old.created_by_id != self.created_by_id
            or old.content_sha256 != self.content_sha256
            or old.correction_reason != self.correction_reason
        ):
            raise ValidationError(
                _("حقول نسخة التقرير الرسمية غير قابلة للتعديل بعد الحفظ.")
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            _("إصدارات التقارير الرسمية append-only — لا حذف نهائي.")
        )


class CorrectionStatus(models.TextChoices):
    PENDING = "pending", _("ينتظر الاعتماد")
    APPROVED = "approved", _("معتمد")
    REJECTED = "rejected", _("مرفوض")
    WITHDRAWN = "withdrawn", _("مسحوب")


class CorrectionQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(_("طلبات تصحيح التقارير لا تُحذف."))

    def update(self, **values):
        raise ValidationError(_("ما قُدّم في طلب التصحيح وما قُرّر فيه لا يتغيران."))


class ReportCorrection(models.Model):
    """طلب تصحيح تقرير صادر: يبقى الأصل نافذاً حتى يعتمد التصحيحَ غيرُ مقدّمه (PRD 9.3، docs/specs/reporting.md §2.8).

    يُحفظ معلّقاً بمحتواه، ثم يُكتب قراره مرة واحدة. يعيد محفِّز الهجرة 0015 الفحوص نفسها على SQL المباشر.
    """

    SUBMITTED_FIELDS = ("report_id", "reason", "submitted_by_id", "submitted_at", "content", "content_sha256", "base_version_no")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report = models.ForeignKey(PeriodicReport, on_delete=models.PROTECT, related_name="corrections")
    reason = models.TextField()
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    submitted_at = models.DateTimeField(auto_now_add=True)
    # ما يعاينه المعتمد بعينه، وبصمته: لا يدخله تغيّر لاحق في البيانات
    content = models.JSONField()
    content_sha256 = models.CharField(max_length=64)
    # آخر نسخة عند التقديم: نسخة الاعتماد بعدها
    base_version_no = models.PositiveIntegerField()
    status = models.CharField(max_length=16, choices=CorrectionStatus.choices, default=CorrectionStatus.PENDING)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    version = models.OneToOneField(ReportVersion, null=True, blank=True, on_delete=models.PROTECT, related_name="correction")

    objects = CorrectionQuerySet.as_manager()

    class Meta:
        ordering = ["-submitted_at"]
        constraints = [
            models.UniqueConstraint(fields=["report"], condition=models.Q(status="pending"), name="uniq_pending_report_correction"),
            models.CheckConstraint(condition=~models.Q(reason=""), name="chk_report_correction_reason"),
            models.CheckConstraint(
                name="chk_report_correction_decision",
                condition=(
                    models.Q(status="pending", decided_by=None, decided_at=None, rejection_reason="", version=None)
                    | (
                        models.Q(decided_by__isnull=False, decided_at__isnull=False)
                        & (
                            models.Q(status="approved", rejection_reason="", version__isnull=False)
                            & ~models.Q(decided_by=models.F("submitted_by"))
                            | models.Q(status="rejected", version=None)
                            & ~models.Q(rejection_reason="")
                            & ~models.Q(decided_by=models.F("submitted_by"))
                            | models.Q(status="withdrawn", rejection_reason="", version=None, decided_by=models.F("submitted_by"))
                        )
                    )
                ),
            ),
        ]

    def __str__(self):
        return f"{self.report_id} — {self.get_status_display()}"

    @property
    def is_pending(self):
        return self.status == CorrectionStatus.PENDING

    def _check_submission(self):
        if not self.reason.strip():
            raise ValidationError(_("سبب التصحيح مطلوب."))
        decided = self.decided_by_id or self.decided_at or self.rejection_reason or self.version_id
        if not self.is_pending or decided or self.base_version_no != latest_version_no(self.report_id):
            raise ValidationError(_("يبدأ طلب التصحيح معلّقاً بلا قرار، وعلى آخر نسخة من التقرير."))

    def _check_decision(self, old):
        changed = any(getattr(self, name) != old[name] for name in self.SUBMITTED_FIELDS)
        if old["status"] != CorrectionStatus.PENDING or self.is_pending or changed:
            raise ValidationError(_("ما قُدّم في طلب التصحيح وما قُرّر فيه لا يتغيران."))
        if (self.decided_by_id == self.submitted_by_id) != (self.status == CorrectionStatus.WITHDRAWN):
            raise ValidationError(_("يعتمد التصحيح أو يرفضه غير مقدّمه، ولا يسحبه إلا مقدّمه (فصل المهام)."))
        if (self.status == CorrectionStatus.REJECTED) != bool(self.rejection_reason.strip()):
            raise ValidationError(_("سبب الرفض إلزامي."))
        if not (self._is_carried_by_version() if self.status == CorrectionStatus.APPROVED else self.version_id is None):
            raise ValidationError(_("يُعتمد التصحيح بنسخته التي صدرت الآن وحدها."))

    def _is_carried_by_version(self):
        """هل نسخته لهذا التقرير، بسببه، بلا علامة مائية، وصدرت بعد تقديمه، وهي الأحدث؟"""
        version = self.version
        return version is not None and (
            version.report_id == self.report_id
            and version.correction_reason == self.reason
            and not version.is_watermarked
            and self.base_version_no < version.version_no == latest_version_no(self.report_id)
        )

    def save(self, *args, **kwargs):
        if self._state.adding:
            self._check_submission()
        else:
            self._check_decision(type(self).objects.filter(pk=self.pk).values("status", *self.SUBMITTED_FIELDS).get())
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("طلبات تصحيح التقارير لا تُحذف."))


def latest_version_no(report_id) -> int:
    """رقم آخر نسخة للتقرير، أو 0."""
    return ReportVersion.objects.filter(report_id=report_id).aggregate(last=models.Max("version_no"))["last"] or 0


class DistributionQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(_("سجل توزيع التقارير append-only — لا حذف."))


class ReportDistribution(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(
        ReportVersion,
        on_delete=models.PROTECT,
        related_name="distributions",
    )
    recipient_entity = models.CharField(max_length=32, choices=RecipientEntity.choices)
    distributed_on = models.DateField()
    channel = models.CharField(max_length=128)
    distribution_password_encrypted = models.BinaryField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="report_distributions_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = DistributionQuerySet.as_manager()

    class Meta:
        ordering = ["-distributed_on", "-created_at"]
        indexes = [
            models.Index(fields=["version", "distributed_on"]),
            models.Index(fields=["recipient_entity", "distributed_on"]),
        ]

    def __str__(self):
        return f"{self.version} → {self.get_recipient_entity_display()} ({self.distributed_on})"

    def delete(self, *args, **kwargs):
        raise ValidationError(_("سجل توزيع التقارير append-only — لا حذف."))


class ReportTextVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    text_key = models.CharField(max_length=32, choices=TextKey.choices)
    body = models.TextField()
    effective_from = models.DateField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="report_texts_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-effective_from", "-created_at"]
        indexes = [
            models.Index(fields=["text_key", "effective_from"]),
        ]

    def __str__(self):
        return f"{self.get_text_key_display()} — نافذ من {self.effective_from}"


class ReportImportBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source_file = models.FileField(upload_to=import_upload_path, max_length=500)
    state = models.CharField(
        max_length=16,
        choices=ImportState.choices,
        default=ImportState.PREVIEWED,
    )
    rows_total = models.PositiveIntegerField(default=0)
    rows_ok = models.PositiveIntegerField(default=0)
    rows_failed = models.PositiveIntegerField(default=0)
    parsed_rows = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="report_imports_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    committed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="report_imports_committed",
    )
    committed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"دفعة ترحيل {self.id} — {self.get_state_display()}"


def _opinion_freeze_guard(instance):
    old = None if instance._state.adding else AnnualAuditOpinion.objects.get(pk=instance.pk)
    if old is None or old.approved_at is None:
        approving = instance.approved_at is not None or instance.approved_by_id is not None
        # الحالة من القاعدة لا من النسخة المحمّلة؛ وما اعتُمد قبل ذلك لا يُفحص
        if approving and (problem := PeriodicReport.objects.get(pk=instance.report_id).opinion_closed()):
            raise ValidationError(problem)
    elif (
        old.body != instance.body
        or old.prepared_by_id != instance.prepared_by_id
        or old.last_edited_by_id != instance.last_edited_by_id
        or old.approved_by_id != instance.approved_by_id
        or old.approved_at != instance.approved_at
    ):
        raise ValidationError(
            _("الرأي المهني المعتمد مُجمَّد ولا يقبل التعديل بعد الاعتماد.")
        )


class AnnualAuditOpinion(models.Model):
    """الرأي المهني المستقل في التقرير السنوي — إدخال يدوي بالكامل (D-08)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report = models.OneToOneField(
        PeriodicReport,
        on_delete=models.PROTECT,
        related_name="annual_opinion",
    )
    body = models.TextField()
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="annual_opinions_prepared",
    )
    # آخر من حرّر نص الرأي (ع-03): يُمنع من الاعتماد كالمُعِدّ تماماً، فلا يعيد أحدٌ كتابة رأي غيره ثم يعتمده.
    last_edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="annual_opinions_last_edited",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="annual_opinions_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=~models.Q(approved_by=models.F("prepared_by")),
                name="annual_opinion_approver_differs_from_preparer",
            ),
            models.CheckConstraint(
                condition=~models.Q(approved_by=models.F("last_edited_by")),
                name="annual_opinion_approver_differs_from_last_editor",
            ),
        ]

    def __str__(self):
        return f"الرأي المهني — {self.report}"

    @property
    def is_complete(self):
        return bool(self.body.strip()) and self.approved_by_id is not None and self.approved_at is not None

    def clean(self):
        if self.approved_by_id is not None:
            if self.approved_by_id == self.prepared_by_id:
                raise ValidationError(_("معتمد الرأي المهني يجب أن يختلف عن مُعِدّه (فصل المهام)."))
            if self.approved_by_id == self.last_edited_by_id:
                raise ValidationError(
                    _("معتمد الرأي المهني يجب أن يختلف عن آخر من حرّر نصه (فصل المهام).")
                )
            if self.approved_at is None:
                raise ValidationError(_("وقت اعتماد الرأي المهني إلزامي عند الاعتماد."))

    def save(self, *args, **kwargs):
        _opinion_freeze_guard(self)
        self.clean()
        super().save(*args, **kwargs)
