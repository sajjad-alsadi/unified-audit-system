"""قيود سجل البريد الصادر والوارد وملفاتها وعدّاد أرقامها (docs/specs/correspondence.md §4 و§5 و§8 و§9)."""
import os
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator
from django.db import models
from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone
from django.utils.translation import get_language, gettext_lazy as _, pgettext_lazy

from apps.accounts.models import Division, HeadTitle

DEPARTMENT_CODE = 4
MAX_BODY_LENGTH = 10_000
MAX_INSTRUCTIONS_LENGTH = 1000


class Direction(models.TextChoices):
    OUTGOING = "outgoing", _("البريد الصادر")
    INCOMING = "incoming", _("البريد الوارد")


class Kind(models.TextChoices):
    READY = "ready", _("صادر جاهز")
    START = "start", _("كتاب بدء مهمة")
    END = "end", _("كتاب انتهاء مهمة")
    GENERAL = "general", _("كتاب عام")
    REPORT = "report", _("تقرير")
    INCOMING = "incoming", _("وارد")


COMPOSED_KINDS = [Kind.START, Kind.END, Kind.GENERAL]  # يُكتب نصها في النظام، ويولَّد ملفها عند اعتمادها


class Purpose(models.TextChoices):
    """غرض الكتاب العام حين يخص مهمة بعينها؛ والفارغ كتاب بلا غرض خاص."""

    CANCELLATION = "cancellation", pgettext_lazy("letter_purpose", "إلغاء مهمة")


# مهمة قيد التقرير وكتب البدء والانتهاء والإلغاء لا تتغير؛ ومهمة غيرها تُربط وتُفك
_FIXED_ENGAGEMENT = Q(kind__in=[Kind.REPORT, Kind.START, Kind.END]) | ~Q(purpose="")


class Status(models.TextChoices):
    DRAFT = "draft", _("مسودة")
    PENDING = "pending", _("قيد الاعتماد")
    APPROVED = "approved", _("معتمد")
    ISSUED = "issued", _("صادر")
    CANCELLED = "cancelled", _("ملغى")
    REGISTERED = "registered", _("مسجّل")
    REFERRED = "referred", _("محال")
    CLOSED = "closed", _("مغلق")


UNNUMBERED_STATUSES = [Status.DRAFT, Status.PENDING]
OUTGOING_STATUSES = [Status.DRAFT, Status.PENDING, Status.APPROVED, Status.ISSUED, Status.CANCELLED]
SIGNABLE_STATUSES = [Status.APPROVED, Status.ISSUED]
INCOMING_STATUSES = [Status.REGISTERED, Status.REFERRED, Status.CLOSED]
# ما بعد الترقيم وحده؛ وما قبله يحكمه outgoing.py
NUMBERED_TRANSITIONS = {
    Status.APPROVED: (Status.ISSUED, Status.CANCELLED),
    Status.ISSUED: (),
    Status.CANCELLED: (),
    Status.REGISTERED: (Status.REFERRED, Status.CLOSED),
    Status.REFERRED: (Status.CLOSED,),
    Status.CLOSED: (Status.REGISTERED, Status.REFERRED),
}


class Issuer(models.IntegerChoices):
    """رمز المُصدِر في رقم الصادر (§4)."""

    DIRECTOR = 1, HeadTitle.DIRECTOR.label
    DEPUTY = 2, HeadTitle.DEPUTY.label
    FINANCIAL = 3, Division.FINANCIAL_AUDIT.label
    CONTROL = 4, Division.CONTROL.label
    SETTLEMENTS = 5, Division.SETTLEMENTS_RECONCILIATION.label
    IT = 6, Division.IT_PAYMENT_SYSTEMS.label


ISSUER_DIVISION = {
    Issuer.FINANCIAL: Division.FINANCIAL_AUDIT,
    Issuer.CONTROL: Division.CONTROL,
    Issuer.SETTLEMENTS: Division.SETTLEMENTS_RECONCILIATION,
    Issuer.IT: Division.IT_PAYMENT_SYSTEMS,
}


class PartyType(models.TextChoices):
    INTERNAL = "internal", _("داخلي")
    EXTERNAL = "external", _("خارجي")
    SHRINE = "abbas_shrine", _("العتبة العباسية المقدسة")
    CENTRAL_BANK = "central_bank", _("البنك المركزي العراقي")


class ReceivedVia(models.TextChoices):
    PAPER = "paper", _("ورقي")
    EMAIL = "email", _("بريد إلكتروني")
    OTHER = "other", _("أخرى")


class Classification(models.TextChoices):
    PUBLIC = "public", _("عامة")
    RESTRICTED = "restricted", _("مقيدة")
    SECRET = "secret", _("سري")
    TOP_SECRET = "top_secret", _("سري للغاية")


class Circulation(models.TextChoices):
    PUBLIC = "public", _("عام")
    INTERNAL = "internal", _("داخلي")
    LIMITED = "limited_distribution", _("محدود التداول")


class FileRole(models.TextChoices):
    ORIGINAL = "original", _("الأصل")
    ATTACHMENT = "attachment", _("مرفق")
    SIGNED = "signed", _("النسخة الموقّعة")


# حكم كل عمود من القيد بعد أن يأخذ رقمه. ينسخه محفِّز القاعدة (هجرات 0007–0010)، فتغييره هنا يحتاج هجرة تحدّث المحفِّز؛
# ويحرس الاتفاقَ وشمولَ كل عمود اختبارا test_correspondence_numbering وtest_correspondence_postgres.
FROZEN_FIELDS = (
    "id",
    "direction",
    "kind",
    "year",
    "number",
    "dated_on",
    "issuer",
    "addressee",
    "signatory_id",
    "signatory_name",
    "signatory_title",
    "report_id",
    "created_by_id",
    "created_at",
    "submitted_by_id",
    "submitted_at",
    "review_requested_from_id",
    "reviewed_by_id",
    "reviewed_at",
    "review_fingerprint",
    "return_reason",
    "approved_by_id",
    "approved_at",
    "body",
    "template_version_id",
    "purpose",
    "refers_to_id",
    "reply_to_id",
    "closes_transaction",
    "commission_source_id",
    "defers_commission_ref",
    "about_report_id",
    "manual_reference",
    "manual_reference_on",
)
CANCEL_FIELDS = ("cancelled_by_id", "cancelled_at", "cancelled_reason")
# بيانات الوارد التي يعدّلها المُسجِّل، ثم المدير ومعاونه (§8.1)، وبيانات إغلاقه
INCOMING_FIELDS = (
    "subject",
    "party_type",
    "party_entity_id",
    "party_name",
    "party_unit",
    "their_number",
    "their_date",
    "received_on",
    "received_via",
    "notes",
    "no_file_reason",
    "closed_by_id",
    "closed_at",
    "close_reason",
    "closed_by_reply_id",
)
FROZEN_OUTGOING_FIELDS = INCOMING_FIELDS
FROZEN_INCOMING_FIELDS = CANCEL_FIELDS
# للحالة مسارها (`NUMBERED_TRANSITIONS`)، والحذف المنطقي يمنعه قيد القاعدة، ولمهمته حكم `has_fixed_engagement`،
# وللإحالة القائمة حكم `_refuse_foreign_referral`، وللتكليف حكم `_refuse_foreign_commission`
RULED_FIELDS = ("status", "is_deleted", "engagement_id", "current_referral_id", "is_commission")
_ALWAYS_CHANGEABLE = ("classification", "circulation_scope", "reopened_at", "reopen_reason", "updated_at")
CHANGEABLE_FIELDS = {
    Direction.OUTGOING: (*CANCEL_FIELDS, *_ALWAYS_CHANGEABLE),
    Direction.INCOMING: (*INCOMING_FIELDS, *_ALWAYS_CHANGEABLE),
}


def user_key(**options):
    return models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", **options)


def file_upload_to(instance, filename):
    extension = os.path.splitext(filename)[1].lower()[:16]
    return f"correspondence/{instance.entry_id}/{uuid.uuid4().hex}{extension}"


class NoDeleteQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(_("لا حذف نهائي من سجل البريد."))

    def bulk_create(self, objs, batch_size=None, ignore_conflicts=False, update_conflicts=False, **kwargs):
        if update_conflicts:
            raise ValidationError(_("لا يُستبدل قيد من سجل البريد ولا ملفه بالإدراج."))
        return super().bulk_create(objs, batch_size, ignore_conflicts, **kwargs)

    bulk_create.alters_data = True


def assigned_to(user):
    """شرط الوارد المحال الآن إلى المستخدم بهويته وشعبته معاً: من نُقل بعد الإحالة ليس المُحال إليه. ونظيره `access.is_current_assignee`."""
    return Q(current_referral__assignee=user, current_referral__division=user.division)


def _awaiting_signed():
    """شرط المرقّم الذي ينتظر نسخته الموقّعة؛ والتقرير ينتظر نسخة موقّعة لآخر إصدار رسمي منه لا لما قبله."""
    from apps.reports.models import ReportVersion

    signed = EntryFile.objects.filter(entry=OuterRef("pk"), role=FileRole.SIGNED, withdrawal__isnull=True)
    versions = ReportVersion.objects.filter(report=OuterRef(OuterRef("report")), is_watermarked=False)
    latest = Subquery(versions.order_by("-version_no").values("pk")[:1])
    return Q(direction=Direction.OUTGOING, status__in=SIGNABLE_STATUSES) & (
        Q(kind=Kind.REPORT) & ~Exists(signed.filter(report_version=latest)) | ~Q(kind=Kind.REPORT) & ~Exists(signed)
    )


class EntryQuerySet(NoDeleteQuerySet):
    """مجموعات السجل السنوية (§4.1): كل قيد في واحدة منها بالضبط، وكلها محسوبة من السنة الجارية بلا علامة محفوظة."""

    def update(self, **kwargs):
        """لا يتجاوز `save()`: ما يتجمد بالترقيم والحالة والإحالة القائمة لا تُكتب هنا لقيد مرقّم."""
        columns = {self.model._meta.get_field(name).attname for name in kwargs}
        if columns & {"reply_to_id", "closed_by_reply_id"}:  # `save()` يفحص القيد الآخر لكل صف
            raise ValidationError(_("لا يُربط الرد بوارده بتعديل جماعي."))
        # لمرجع التكليف في المهمة وكتبها أثر يتبع فك الربط، فلا يُفك هنا (`commissions.clear_reference`)
        if columns & {"is_commission", "commission_source_id"} or (
            "engagement_id" in columns and self.filter(is_commission=True).exists()
        ):
            raise ValidationError(_("لا يُغيَّر ربط الوارد المكلِّف بمهمته بتعديل جماعي."))
        # كذلك: مصدرا كتاب الانتهاء من مهمته نفسها
        if "about_report_id" in columns or (columns & {"engagement_id", "refers_to_id"} and self.filter(kind=Kind.END).exists()):
            raise ValidationError(_("لا يُغيَّر تقرير كتاب الانتهاء ولا كتاب بدئه ولا مهمته بتعديل جماعي."))
        numbered = self.filter(number__isnull=False)
        for rows, frozen in (
            (numbered, (*FROZEN_FIELDS, "status", "current_referral_id")),
            (numbered.filter(direction=Direction.OUTGOING), FROZEN_OUTGOING_FIELDS),
            (numbered.filter(direction=Direction.INCOMING), FROZEN_INCOMING_FIELDS),
            (numbered.filter(_FIXED_ENGAGEMENT), ("engagement_id",)),
        ):
            if columns.intersection(frozen) and rows.exists():
                raise ValidationError(_("القيد المرقّم لا يتغير رقمه ولا تاريخه ولا محتوى كتابه."))
        return super().update(**kwargs)

    update.alters_data = True

    def referred_to(self, user):
        """المحال إليه الآن، ومنه ما أُغلق ولم يُحَل إلى غيره."""
        return self.filter(assigned_to(user))

    def overdue(self, on):
        """المحال الذي سبقت مهلته اليوم `on`."""
        return self.filter(status=Status.REFERRED, current_referral__due_on__lt=on)

    def awaiting_signed(self):
        return self.filter(_awaiting_signed())

    def with_awaiting(self):
        return self.annotate(is_awaiting=models.ExpressionWrapper(_awaiting_signed(), output_field=models.BooleanField()))

    def current(self, year):
        """قيود السنة الجارية، وكل ما لم يُرقَّم بعد أياً كان تاريخ إنشائه."""
        return self.filter(Q(year__isnull=True) | Q(year__gte=year))

    def open_from_previous(self, year):
        """من سنة سابقة ولم يكتمل، أو أُعيد فتحه."""
        return self.filter(~self._completed(), year__lt=year)

    def archived(self, year):
        return self.filter(self._completed(), year__lt=year)

    @staticmethod
    def _completed():
        issued = Q(status=Status.ISSUED) & ~_awaiting_signed()
        return Q(reopened_at__isnull=True) & (Q(status__in=[Status.CLOSED, Status.CANCELLED]) | issued)


class AppendOnlyQuerySet(NoDeleteQuerySet):
    def update(self, **kwargs):
        raise ValidationError(_("هذه الصفوف من سجل البريد إضافة فقط ولا تقبل التعديل."))


class Entry(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    direction = models.CharField(max_length=16, choices=Direction.choices)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    status = models.CharField(max_length=16, choices=Status.choices)
    # فارغة معاً حتى يُمنح الرقم: عند الاعتماد للصادر وعند التسجيل للوارد
    year = models.PositiveSmallIntegerField(null=True, blank=True)
    number = models.PositiveIntegerField(null=True, blank=True)
    dated_on = models.DateField(null=True, blank=True)

    issuer = models.PositiveSmallIntegerField(choices=Issuer.choices, null=True, blank=True)
    addressee = models.CharField(max_length=500, blank=True)
    subject = models.CharField(max_length=500)
    # للكتاب المحرَّر وحده: نصه، ونسخة القالب التي أُعدّ منها، وغرضه، والكتاب الذي يشير إليه
    body = models.TextField(blank=True, validators=[MaxLengthValidator(MAX_BODY_LENGTH)])
    template_version = models.ForeignKey("TemplateVersion", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    purpose = models.CharField(max_length=16, choices=Purpose.choices, blank=True)
    refers_to = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="referring_entries")
    # لكتاب الانتهاء: أول تقرير نتائج صدر لمهمته، وكتاب بدئها في `refers_to`، أو عدده وتاريخه يدوياً إن كان خارج النظام (§6.2)
    about_report = models.ForeignKey(
        "reports.PeriodicReport", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    manual_reference = models.CharField(max_length=100, blank=True)
    manual_reference_on = models.DateField(null=True, blank=True)
    # للصادر غير التقرير: الوارد الذي يرد عليه، وهل يُغلقه حين يصدر (§8.2). يضبطهما `outgoing.set_reply` ويتجمدان بالترقيم
    reply_to = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="replies")
    closes_transaction = models.BooleanField(default=True)
    # للكتاب المحرَّر: نصه المحفوظ يحمل حقوله البنيوية (`templating.DEFERRED`) رموزاً وأقواس قيمه مضعّفة، ويُقرأ بـ`printed_*` (§7.3).
    # يثبت النص بالترقيم
    defers_commission_ref = models.BooleanField(default=False)
    # للكتاب المرقّم الذي طُبع فيه المرجع: الوارد المكلِّف وقتها، فيتبعه تصنيفه ولو تغيّر ربط أي منهما بعده (§8.3)
    commission_source = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    signatory = user_key(null=True, blank=True)
    # الاسم والمنصب المطبوعان، يُجمَّدان عند الاعتماد (§5.3)
    signatory_name = models.CharField(max_length=200, blank=True)
    signatory_title = models.CharField(max_length=200, blank=True)

    created_by = user_key()
    submitted_by = user_key(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    review_requested_from = user_key(null=True, blank=True)
    reviewed_by = user_key(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_fingerprint = models.CharField(max_length=64, blank=True)
    return_reason = models.TextField(blank=True)
    approved_by = user_key(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = user_key(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_reason = models.TextField(blank=True)

    party_type = models.CharField(max_length=16, choices=PartyType.choices, blank=True)
    party_entity = models.ForeignKey(
        "universe.AuditableEntity", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    party_name = models.CharField(max_length=300, blank=True)
    party_unit = models.CharField(max_length=300, blank=True)
    their_number = models.CharField(max_length=100, blank=True)
    their_date = models.DateField(null=True, blank=True)
    received_on = models.DateField(null=True, blank=True)
    received_via = models.CharField(max_length=16, choices=ReceivedVia.choices, blank=True)
    notes = models.TextField(blank=True)
    no_file_reason = models.TextField(blank=True)
    closed_by = user_key(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    close_reason = models.TextField(blank=True)
    # الرد النهائي الذي أغلقه؛ والإغلاق اليدوي يمسحه. يبقى بعد إعادة الفتح مع بيانات آخر إغلاق
    closed_by_reply = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    # للوارد وحده: آخر إحالاته، ومنها رؤية المُحال إليه والمهلة. يضبطها `referrals.refer` وتبقى بعد الإغلاق
    current_referral = models.ForeignKey("Referral", null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    engagement = models.ForeignKey(
        "engagements.Engagement",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="correspondence_entries",
    )
    # للوارد: هو تكليف مهمته غير المجدولة، ومنه مرجعها (§8.3). يضبطه `commissions.link_commission`
    is_commission = models.BooleanField(default=False)
    report = models.ForeignKey(
        "reports.PeriodicReport",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="correspondence_entries",
    )
    classification = models.CharField(max_length=32, choices=Classification.choices, default=Classification.SECRET)
    circulation_scope = models.CharField(max_length=32, choices=Circulation.choices, default=Circulation.LIMITED)
    # يضبطه `entries.reopen`، ولا يمسحه إلا ما يعيد القيد مكتملاً: الإغلاق، أو نسخة موقّعة، أو `entries.rearchive`
    reopened_at = models.DateTimeField(null=True, blank=True)
    # سبب آخر إعادة فتح؛ يبقى بعد عودة القيد، وهو موضع حفظه الوحيد لقيد «سري للغاية» لأن حدث التدقيق لا يحمله
    reopen_reason = models.TextField(blank=True)

    is_deleted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = EntryQuerySet.as_manager()

    class Meta:
        ordering = ["-year", "-number", "-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["year", "direction", "number"], name="uniq_correspondence_number"),
            models.UniqueConstraint(
                fields=["report"], condition=Q(kind=Kind.REPORT), name="uniq_correspondence_report_entry"
            ),
            models.CheckConstraint(
                condition=Q(year__isnull=True, number__isnull=True, dated_on__isnull=True)
                | Q(year__isnull=False, number__isnull=False, dated_on__isnull=False),
                name="chk_correspondence_number_with_date",
            ),
            models.CheckConstraint(
                condition=Q(direction=Direction.OUTGOING, status__in=OUTGOING_STATUSES)
                | Q(direction=Direction.INCOMING, status__in=INCOMING_STATUSES),
                name="chk_correspondence_status_direction",
            ),
            models.CheckConstraint(
                condition=Q(status__in=UNNUMBERED_STATUSES, number__isnull=True)
                | (~Q(status__in=UNNUMBERED_STATUSES) & Q(number__isnull=False)),
                name="chk_correspondence_status_number",
            ),
            models.CheckConstraint(
                condition=Q(direction=Direction.INCOMING) | Q(number__isnull=True) | Q(issuer__isnull=False),
                name="chk_correspondence_outgoing_issuer",
            ),
            models.CheckConstraint(
                condition=Q(is_deleted=False) | Q(number__isnull=True),
                name="chk_correspondence_numbered_kept",
            ),
            # تاريخ القيد يوم اعتماد الصادر ويوم تسجيل الوارد، ومن اليوم نفسه سنته (§4.1)
            models.CheckConstraint(
                condition=Q(dated_on__isnull=True) | Q(dated_on__year=models.F("year")),
                name="chk_correspondence_year_of_date",
            ),
            models.CheckConstraint(
                condition=~Q(kind=Kind.START) | Q(engagement__isnull=False),
                name="chk_correspondence_start_engagement",
            ),
            models.CheckConstraint(
                condition=Q(purpose="") | Q(kind=Kind.GENERAL, engagement__isnull=False, refers_to__isnull=False),
                name="chk_correspondence_purpose",
            ),
            models.CheckConstraint(
                condition=~Q(kind__in=COMPOSED_KINDS) | Q(number__isnull=True) | ~Q(body=""),
                name="chk_correspondence_composed_body",
            ),
            models.UniqueConstraint(
                fields=["engagement"],
                condition=Q(kind=Kind.START, is_deleted=False) & ~Q(status=Status.CANCELLED),
                name="uniq_correspondence_active_start",
            ),
            models.UniqueConstraint(
                fields=["engagement"],
                condition=Q(purpose=Purpose.CANCELLATION, is_deleted=False) & ~Q(status=Status.CANCELLED),
                name="uniq_correspondence_active_cancellation",
            ),
            # مدير القسم وحده يوقّع كتاب الانتهاء (§5.3)
            models.CheckConstraint(
                condition=Q(
                    kind=Kind.END,
                    engagement__isnull=False,
                    about_report__isnull=False,
                    issuer__isnull=False,
                    issuer=Issuer.DIRECTOR,
                )
                | (~Q(kind=Kind.END) & Q(about_report__isnull=True, manual_reference="", manual_reference_on__isnull=True)),
                name="chk_correspondence_end_letter",
            ),
            models.CheckConstraint(
                condition=Q(manual_reference="", manual_reference_on__isnull=True)
                | (~Q(manual_reference="") & Q(manual_reference_on__isnull=False, refers_to__isnull=True)),
                name="chk_correspondence_manual_reference",
            ),
            models.UniqueConstraint(
                fields=["engagement"],
                condition=Q(kind=Kind.END, is_deleted=False) & ~Q(status=Status.CANCELLED),
                name="uniq_correspondence_active_end",
            ),
            # مسجّل: لم يُحَل قط. محال: له إحالة. والمغلق بأيهما
            models.CheckConstraint(
                condition=Q(direction=Direction.OUTGOING, current_referral__isnull=True)
                | Q(direction=Direction.INCOMING, status=Status.REGISTERED, current_referral__isnull=True)
                | Q(direction=Direction.INCOMING, status=Status.REFERRED, current_referral__isnull=False)
                | Q(direction=Direction.INCOMING, status=Status.CLOSED),
                name="chk_correspondence_referral_status",
            ),
            models.CheckConstraint(
                condition=Q(reply_to__isnull=True) | (Q(direction=Direction.OUTGOING) & ~Q(kind=Kind.REPORT)),
                name="chk_correspondence_reply_kind",
            ),
            models.CheckConstraint(
                condition=Q(closed_by_reply__isnull=True) | Q(direction=Direction.INCOMING),
                name="chk_correspondence_closed_by_reply",
            ),
            models.CheckConstraint(
                condition=Q(is_commission=False) | Q(direction=Direction.INCOMING, engagement__isnull=False),
                name="chk_correspondence_commission",
            ),
            models.UniqueConstraint(
                fields=["engagement"], condition=Q(is_commission=True), name="uniq_correspondence_commission"
            ),
            models.CheckConstraint(
                condition=Q(commission_source__isnull=True) | Q(kind__in=COMPOSED_KINDS, number__isnull=False),
                name="chk_correspondence_commission_source",
            ),
            models.CheckConstraint(
                condition=Q(defers_commission_ref=False)
                | Q(kind__in=COMPOSED_KINDS, engagement__isnull=False, number__isnull=True),
                name="chk_correspondence_deferred_reference",
            ),
        ]

    def __str__(self):
        # بلا موضوع ولا جهة: قد يكون القيد «سري للغاية»
        return f"{self.get_kind_display()} {self.reference}".strip()

    @property
    def reference(self) -> str:
        if self.number is None:
            return ""
        if self.direction == Direction.OUTGOING:
            return f"{DEPARTMENT_CODE}/{self.issuer}/{self.number}"
        return f"{self.number}/{self.year}"

    @property
    def is_composed(self) -> bool:
        return self.kind in COMPOSED_KINDS

    @property
    def is_about_engagement(self) -> bool:
        """كتاب بدء مهمة أو انتهائها أو إلغائها: مُصدِره مدير القسم، ومهمته ثابتة."""
        return self.kind in (Kind.START, Kind.END) or self.purpose != ""

    @property
    def has_fixed_engagement(self) -> bool:
        return self.kind == Kind.REPORT or self.is_about_engagement

    @property
    def was_closed(self) -> bool:
        """أُغلق مرة ولو أُعيد فتحه."""
        return self.status == Status.CLOSED or self.reopened_at is not None

    @property
    def left_registrar(self) -> bool:
        """أُحيل أو أُغلق مرة: بعدها لا يغيّر الوارد وملفاته إلا المدير ومعاونه (§8.1)."""
        return self.was_closed or self.current_referral_id is not None

    @property
    def is_overdue(self) -> bool:
        """علامة محسوبة لا حالة (§8.2). ونظيرها `overdue`؛ ومهلة اليوم نفسه ليست متأخرة."""
        if self.status != Status.REFERRED or self.current_referral.due_on is None:
            return False
        return self.current_referral.due_on < timezone.localdate()

    @property
    def is_from_previous_year(self) -> bool:
        return self.year is not None and self.year < timezone.localdate().year

    @property
    def is_archived(self) -> bool:
        """من سنة انتهت واكتمل، فهو للقراءة فقط (§4.1). يُقرأ من القاعدة بتعريف `archived` نفسه."""
        return self.is_from_previous_year and Entry.objects.archived(timezone.localdate().year).filter(pk=self.pk).exists()

    @property
    def party_display(self) -> str:
        """الجهة كما قُيّدت؛ والواجهة الإنكليزية تعرض مقابلها إن وُجد."""
        if self.direction == Direction.OUTGOING:
            return self.printed_addressee
        if self.party_type in (PartyType.SHRINE, PartyType.CENTRAL_BANK):
            return self.get_party_type_display()
        if self.party_entity_id and get_language() == "en":
            return self.party_entity.name_en or self.party_name
        return self.party_name

    @property
    def printed_addressee(self) -> str:
        return self._printed(self.addressee)

    @property
    def printed_subject(self) -> str:
        return self._printed(self.subject)

    @property
    def printed_body(self) -> str:
        return self._printed(self.body)

    def _printed(self, text) -> str:
        """النص كما يُعرض ويُطبع: الحقول البنيوية بقيمها الآن، والأقواس كما وردت. وما لا يؤجّلها نصه هو نفسه."""
        from apps.correspondence.templating import deferred_names, deferred_values, render

        if not self.defers_commission_ref:
            return text
        return render(text, deferred_values(self) if deferred_names(text) else {})  # نص بلا حقول لا يقرأ مصادرها

    @property
    def deferred_reference(self) -> str | None:
        """مرجع تكليف المهمة الآن، أو None للمجدولة: لا مرجع لها، فالحقل في كتابها بلا قيمة."""
        return self.engagement.commission_ref if self.engagement.is_unscheduled else None

    @property
    def start_reference(self) -> tuple:
        """(العدد، التاريخ) لكتاب البدء في كتاب الانتهاء: من السجل، أو من المرجع اليدوي، أو (None, None)."""
        if self.refers_to_id:
            return self.refers_to.reference, self.refers_to.dated_on
        return self.manual_reference or None, self.manual_reference_on

    @property
    def safe_name(self) -> str:
        """المرجع اسماً لملف؛ تُضاف السنة إلى الصادر لأن صيغته بلا سنة ورقمه يتكرر."""
        name = self.reference.replace("/", "-")
        return f"{name}-{self.year}" if name and self.direction == Direction.OUTGOING else name

    def save(self, *args, **kwargs):
        if not self._state.adding:
            self._refuse_change_after_number()
        self._refuse_foreign_referral()
        self._refuse_foreign_reply()
        self._refuse_foreign_commission()
        self._refuse_foreign_sources()
        super().save(*args, **kwargs)

    def _refuse_foreign_referral(self):
        """الإحالة القائمة من إحالات القيد نفسه، ولا تُفرَّغ بعد ضبطها وإلا عاد التعديل إلى المُسجِّل."""
        if self.current_referral_id is None:
            forgotten = Entry.objects.filter(pk=self.pk, current_referral__isnull=False).exists()
        else:
            forgotten = not Referral.objects.filter(pk=self.current_referral_id, entry_id=self.pk).exists()
        if forgotten:
            raise ValidationError(_("الإحالة القائمة لا تكون إلا من إحالات القيد نفسه، ولا تُمسح."))

    def _refuse_foreign_reply(self):
        """الرد إلى وارد، والوارد لا يُغلقه إلا رد نهائي عليه صدر؛ فيُحفظ الرد قبل إغلاق وارده."""
        if self.reply_to_id and not Entry.objects.filter(pk=self.reply_to_id, direction=Direction.INCOMING).exists():
            raise ValidationError(_("لا يكون الرد إلا على وارد."))
        final = Entry.objects.filter(reply_to=self.pk, closes_transaction=True, status=Status.ISSUED)
        if self.closed_by_reply_id and not final.filter(pk=self.closed_by_reply_id).exists():
            raise ValidationError(_("لا يُغلق الوارد برد إلا بعد صدوره، وهو رد نهائي عليه."))

    def _refuse_foreign_commission(self):
        """التكليف وارد له مهمة غير مجدولة، ومصدر المرجع المطبوع وارد."""
        if self.is_commission and not (
            self.direction == Direction.INCOMING and self.engagement_id and self.engagement.is_unscheduled
        ):
            raise ValidationError(_("لا يكون التكليف إلا وارداً مربوطاً بمهمة غير مجدولة."))
        source = Entry.objects.filter(pk=self.commission_source_id, direction=Direction.INCOMING)
        if self.commission_source_id and not source.exists():
            raise ValidationError(_("لا يكون مصدر مرجع التكليف إلا وارداً."))

    def _refuse_foreign_sources(self):
        """كتاب الانتهاء عن تقرير نتائج صادر لمهمته، ويشير إلى كتاب بدئها هي."""
        if self.kind != Kind.END:
            return
        from apps.reports.models import PeriodicReport

        report = PeriodicReport.objects.issued_results().filter(pk=self.about_report_id, engagement=self.engagement_id)
        start = Entry.objects.filter(pk=self.refers_to_id, kind=Kind.START, engagement=self.engagement_id)
        if not report.exists() or (self.refers_to_id and not start.exists()):
            raise ValidationError(_("كتاب الانتهاء عن تقرير نتائج صادر لمهمته نفسها، وعن كتاب بدئها."))

    def _refuse_change_after_number(self):
        old = type(self).objects.filter(pk=self.pk, number__isnull=False).values().first()
        if old is None:
            return
        frozen = FROZEN_FIELDS
        frozen += FROZEN_OUTGOING_FIELDS if old["direction"] == Direction.OUTGOING else FROZEN_INCOMING_FIELDS
        if old["kind"] in (Kind.REPORT, Kind.START, Kind.END) or old["purpose"]:
            frozen += ("engagement_id",)
        if any(old[field] != getattr(self, field) for field in frozen):
            raise ValidationError(_("القيد المرقّم لا يتغير رقمه ولا تاريخه ولا محتوى كتابه."))
        if self.status in UNNUMBERED_STATUSES:
            raise ValidationError(_("القيد المرقّم لا يعود إلى مسودة ولا إلى قيد الاعتماد."))
        if self.status != old["status"] and self.status not in NUMBERED_TRANSITIONS[old["status"]]:
            raise ValidationError(_("انتقال حالة القيد غير مسموح."))
        if self.is_deleted:
            raise ValidationError(_("القيد المرقّم لا يُحذف."))

    def delete(self, *args, **kwargs):
        raise ValidationError(_("لا حذف نهائي من سجل البريد."))


class AppendOnlyModel(models.Model):
    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(_("هذه الصفوف من سجل البريد إضافة فقط ولا تقبل التعديل."))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("لا حذف نهائي من سجل البريد."))


class EntryParticipant(AppendOnlyModel):
    """من شارك في إعداد محتوى الكتاب، فلا يعتمده (§5.2). لا يُمسح أحد منهم."""

    entry = models.ForeignKey(Entry, on_delete=models.PROTECT, related_name="participants")
    user = user_key()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["entry", "user"], name="uniq_correspondence_participant"),
        ]

    def __str__(self):
        return f"{self.entry} — {self.user}"


class Referral(AppendOnlyModel):
    """إحالة وارد إلى موظف واحد (§8.2). تغيير التوجيه أو المهلة إحالة جديدة، فيبقى تاريخ الإحالات كله."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    entry = models.ForeignKey(Entry, on_delete=models.PROTECT, related_name="referrals")
    assignee = user_key()
    # شعبة المُحال إليه لحظة الإحالة: من نُقل بعدها تسقط رؤيته (§10)
    division = models.CharField(max_length=32, choices=Division.choices, blank=True)
    instructions = models.TextField(blank=True, validators=[MaxLengthValidator(MAX_INSTRUCTIONS_LENGTH)])
    due_on = models.DateField(null=True, blank=True)
    referred_by = user_key()
    referred_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["entry", "-referred_at"]

    def __str__(self):
        return f"{self.entry} — {self.assignee}"


class EntryFile(AppendOnlyModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    entry = models.ForeignKey(Entry, on_delete=models.PROTECT, related_name="files")
    role = models.CharField(max_length=16, choices=FileRole.choices)
    file = models.FileField(upload_to=file_upload_to, max_length=500)
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100, blank=True)
    size_bytes = models.BigIntegerField()
    sha256 = models.CharField(max_length=64)
    # إقرار الرافع بمطابقة النسخة الموقّعة للأصل وحملها الرقم الصحيح (§5.5)
    match_attested = models.BooleanField(default=False)
    report_version = models.ForeignKey(
        "reports.ReportVersion", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    uploaded_by = user_key()
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["entry", "uploaded_at"]

    def __str__(self):
        return f"{self.entry} — {self.get_role_display()}"

    @property
    def is_generated(self) -> bool:
        """ولّده النظام عند اعتماد كتاب محرَّر، فلا فحص برمجيات خبيثة له."""
        return self.role == FileRole.ORIGINAL and self.entry.is_composed


class FileWithdrawal(AppendOnlyModel):
    """سحب ملف مرفوع بالخطأ، مستقلاً عن الملف وبصمته (§9)."""

    file = models.OneToOneField(EntryFile, on_delete=models.PROTECT, related_name="withdrawal")
    by = user_key()
    at = models.DateTimeField(auto_now_add=True)
    reason = models.TextField()

    def __str__(self):
        return str(self.file)


class RegisterCounter(models.Model):
    """آخر رقم مُنح لكل (سنة، اتجاه)؛ لا يُكتب إلا من numbering.py بعد قفل الصف."""

    year = models.PositiveSmallIntegerField()
    direction = models.CharField(max_length=16, choices=Direction.choices)
    last_number = models.PositiveIntegerField(default=0)
    # فارغ لعدّاد سنة لاحقة أنشأه النظام
    opening_number = models.PositiveIntegerField(null=True, blank=True)
    opened_by = user_key(null=True, blank=True)
    opened_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["year", "direction"], name="uniq_correspondence_counter"),
        ]

    def __str__(self):
        return f"{self.get_direction_display()} {self.year}"


class TemplateKey(models.TextChoices):
    """قوالب الكتب (§7.2)؛ والكتاب العام بلا قالب."""

    START_SCHEDULED = "start_scheduled", _("كتاب بدء مهمة مجدولة")
    START_UNSCHEDULED = "start_unscheduled", _("كتاب بدء مهمة غير مجدولة")
    END_SCHEDULED = "end_scheduled", _("كتاب انتهاء مهمة مجدولة")
    END_UNSCHEDULED = "end_unscheduled", _("كتاب انتهاء مهمة غير مجدولة")


class TemplateStatus(models.TextChoices):
    DRAFT = "draft", _("مسودة")
    ACTIVE = "active", pgettext_lazy("template_version", "مفعّلة")
    ARCHIVED = "archived", _("مؤرشفة")
    DISCARDED = "discarded", _("مهملة")


class LetterTemplate(models.Model):
    """قالب كتاب. صفه هو القفل لكل عمل على نسخه."""

    key = models.CharField(max_length=32, choices=TemplateKey.choices, unique=True)

    def __str__(self):
        return self.get_key_display()


class TemplateVersionQuerySet(NoDeleteQuerySet):
    def update(self, **kwargs):
        """لا يتجاوز `save()`: غير المسودة لا يتغير منها هنا شيء."""
        if self.exclude(status=TemplateStatus.DRAFT).exists():
            raise ValidationError(frozen_version_message())
        return super().update(**kwargs)

    update.alters_data = True


def frozen_version_message():
    return _("نسخة القالب لا تتغير بعد تفعيلها أو إهمالها.")


class TemplateVersion(models.Model):
    """نسخة من نص قالب (§7.4). ما غادر المسودة لا يتغير منه إلا أرشفة المفعّلة، ولا يُحذف شيء منها."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    template = models.ForeignKey(LetterTemplate, on_delete=models.PROTECT, related_name="versions")
    version_no = models.PositiveIntegerField()
    status = models.CharField(max_length=16, choices=TemplateStatus.choices, default=TemplateStatus.DRAFT)
    addressee = models.CharField(max_length=500)
    subject = models.CharField(max_length=500)
    body = models.TextField(validators=[MaxLengthValidator(MAX_BODY_LENGTH)])
    # فارغان للنسخة المزروعة: اعتماد المواصفة اعتماد لها
    created_by = user_key(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    previewed_at = models.DateTimeField(null=True, blank=True)
    activated_by = user_key(null=True, blank=True)
    activated_at = models.DateTimeField(null=True, blank=True)

    objects = TemplateVersionQuerySet.as_manager()

    class Meta:
        ordering = ["template", "-version_no"]
        constraints = [
            models.UniqueConstraint(fields=["template", "version_no"], name="uniq_letter_template_version_no"),
            models.UniqueConstraint(fields=["template"], condition=Q(status="active"), name="uniq_letter_template_active"),
            models.UniqueConstraint(fields=["template"], condition=Q(status="draft"), name="uniq_letter_template_draft"),
        ]

    def __str__(self):
        return f"{self.template} — {self.version_no}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            self._refuse_change_after_draft()
        super().save(*args, **kwargs)

    def _refuse_change_after_draft(self):
        old = type(self).objects.filter(pk=self.pk).exclude(status=TemplateStatus.DRAFT).values().first()
        if old is None:
            return
        changed = {field for field, value in old.items() if value != getattr(self, field)}
        archiving = (old["status"], self.status) == (TemplateStatus.ACTIVE, TemplateStatus.ARCHIVED)
        if changed != ({"status"} if archiving else set()):
            raise ValidationError(frozen_version_message())

    def delete(self, *args, **kwargs):
        raise ValidationError(_("لا حذف نهائي من سجل البريد."))


class TemplateEditor(AppendOnlyModel):
    """من أنشأ النسخة أو عدّلها، فلا يفعّلها (§7.4). لا يُمسح أحد منهم."""

    version = models.ForeignKey(TemplateVersion, on_delete=models.PROTECT, related_name="editors")
    user = user_key()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["version", "user"], name="uniq_letter_template_editor"),
        ]

    def __str__(self):
        return f"{self.version} — {self.user}"


class GapKind(models.TextChoices):
    """الكتب التي تُحسب نواقصها (§6.4)."""

    START = "start", _("كتاب بدء المهمة")
    END = "end", _("كتاب انتهاء المهمة")
    CANCELLATION = "cancellation", _("كتاب إلغاء المهمة")


class GapDismissal(AppendOnlyModel):
    """بند نقص أُغلق بسبب موثّق (§6.4)، فلا يُطلب كتابه ولا يُنشأ. لا رجوع عنه."""

    engagement = models.ForeignKey("engagements.Engagement", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=16, choices=GapKind.choices)
    reason = models.TextField()
    # فارغ لما استثناه الترحيل وحده: مهمة انتهت قبل تشغيل كتاب بدئها (0006) أو انتهائها (0010)
    by = user_key(null=True, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["engagement", "kind"], name="uniq_correspondence_gap_dismissal"),
            models.CheckConstraint(
                condition=Q(by__isnull=False) | Q(kind__in=[GapKind.START, GapKind.END]),
                name="chk_correspondence_gap_dismissal_actor",
            ),
        ]

    def __str__(self):
        return f"{self.engagement} — {self.get_kind_display()}"

    def save(self, *args, **kwargs):
        if self.by_id is None:
            raise ValidationError(_("إغلاق البند يحتاج حساب من أغلقه."))
        super().save(*args, **kwargs)
