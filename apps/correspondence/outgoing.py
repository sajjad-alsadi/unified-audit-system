"""دورة الصادر الجاهز: مسودة، تقديم، مراجعة، إعادة، اعتماد، إلغاء، نسخة موقّعة (docs/specs/correspondence.md §5 و§9 و§10).

كل إجراء يبدأ من `visible_entries` فالقيد خارج النطاق 404، ويقفل صفوفه كلها قبل أول `record`
بترتيب: المهمة، ثم القيد، ثم العدّاد. وتُفحص الصلاحية ثم الحالة على الصف المقفل.
وما يصدر عن صفحة عرضت المحتوى (تعديل، تقديم، مراجعة، اعتماد) يحمل `seen_fingerprint`، بصمة ما رآه المستخدم،
ويُرفض إن غابت أو لم تطابق المحتوى الآن، فلا يُختم ولا يُستبدل ما لم يره.
قيد التقرير لا تخدمه هنا إلا `attach_signed`؛ ولبقية الدوال هو غير موجود.
"""
import hashlib
import json

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.accounts.eligibility import DIVISION_HEAD_ROLES, eligible_roles
from apps.accounts.models import HeadTitle, User, users_with_permission_q
from apps.correspondence import files
from apps.correspondence.access import visible_entries, visible_files
from apps.correspondence.common import (
    clean_reason,
    clean_text,
    field_changes,
    is_preparer,
    locked_engagement,
    locked_entry,
    record,
    validate_entry,
)
from apps.correspondence.models import (
    ISSUER_DIVISION,
    Direction,
    Entry,
    EntryFile,
    EntryParticipant,
    FileRole,
    FileWithdrawal,
    Issuer,
    Kind,
    Status,
)
from apps.correspondence.numbering import grant_number, today
from apps.engagements.models import Engagement

LETTER_KINDS = [Kind.READY]  # قائمة سماح: نوع يُضاف لاحقاً لا يمر بهذه الدورة حتى يُدرج هنا
SIGNED_KINDS = [*LETTER_KINDS, Kind.REPORT]
EDITABLE_STATUSES = [Status.DRAFT, Status.PENDING]
TEXT_FIELDS = ("addressee", "subject")
CONTENT_FIELDS = (*TEXT_FIELDS, "issuer", "signatory_id")
ISSUER_TITLE = {Issuer.DIRECTOR: HeadTitle.DIRECTOR, Issuer.DEPUTY: HeadTitle.DEPUTY}
REPLACED_REASON = "استُبدل بملف أحدث"  # يُحفظ بالعربية كبقية بيانات القيد


def create_ready(data: dict, upload, *, actor, ip, pan_attestation) -> Entry:
    """ينشئ مسودة صادر جاهز بملفها النهائي، ومن رفعه أول المشاركين في إعدادها."""
    _require(actor, "correspondence.prepare")
    if not upload:
        raise ValidationError({"file": _("ارفع ملف الكتاب النهائي بصيغة PDF.")})
    with files.discard_on_failure(), transaction.atomic():
        engagement = locked_engagement(actor, data.get("engagement"), field="engagement")
        entry = Entry(
            direction=Direction.OUTGOING,
            kind=Kind.READY,
            status=Status.DRAFT,
            issuer=Issuer.DIRECTOR,
            created_by=actor,
            engagement=engagement,
            classification=data["classification"],
            circulation_scope=data["circulation_scope"],
        )
        _apply(entry, data)
        entry.save()
        EntryParticipant.objects.create(entry=entry, user=actor)
        _store(entry, upload, FileRole.ORIGINAL, actor, ip, pan_attestation)
        record(
            "outgoing_created",
            entry,
            actor,
            ip,
            issuer=entry.issuer,
            signatory_id=_key(entry.signatory_id),
            classification=entry.classification,
            circulation_scope=entry.circulation_scope,
            engagement_id=_key(entry.engagement_id),
        )
    return entry


def update_draft(entry_id, data: dict, *, seen_fingerprint, actor, ip, upload=None, pan_attestation=False) -> Entry:
    """يعدّل محتوى الكتاب أو يستبدل ملفه، فيعود قيد الاعتماد إلى مسودة. ما غاب من `data` يبقى، والتصنيف والمهمة لا يُعدَّلان هنا."""
    with files.discard_on_failure(), transaction.atomic():
        entry = _locked_letter(actor, entry_id)
        _require_editable(actor, entry)
        _require_seen(entry, seen_fingerprint)
        old = {field: getattr(entry, field) for field in CONTENT_FIELDS}
        _apply(entry, data)
        changes = field_changes(entry, old)
        if not changes and not upload:
            return entry
        was_pending = _content_changed(entry, actor)
        if upload:
            for previous in files.active_files(entry, FileRole.ORIGINAL):
                files.withdraw(_of(entry, previous), REPLACED_REASON, actor=actor, ip=ip)
            _store(entry, upload, FileRole.ORIGINAL, actor, ip, pan_attestation)
        _record_update(entry, actor, ip, was_pending, [*changes, *(["original"] if upload else [])], changes)
    return entry


def add_attachment(entry_id, upload, *, actor, ip, pan_attestation) -> EntryFile:
    with files.discard_on_failure(), transaction.atomic():
        entry = _locked_letter(actor, entry_id)
        _require_editable(actor, entry)
        was_pending = _content_changed(entry, actor)
        row = _store(entry, upload, FileRole.ATTACHMENT, actor, ip, pan_attestation)
        _record_update(entry, actor, ip, was_pending, ["attachments"])
    return row


def delete_draft(entry_id, *, actor, ip) -> None:
    """حذف منطقي لمسودة، لمن أعدّها أو للمدير ومعاونه."""
    with transaction.atomic():
        entry = _locked_letter(actor, entry_id)
        _require_preparer(actor, entry)
        if entry.status != Status.DRAFT:
            raise ValidationError(_("لا تُحذف إلا المسودة."))
        entry.is_deleted = True
        entry.save()
        record("outgoing_draft_deleted", entry, actor, ip)


def submit(entry_id, *, seen_fingerprint, actor, ip, reviewer=None) -> Entry:
    """يقدّم المسودة للاعتماد؛ والمراجع إلزامي إن شارك المدير في إعدادها، ومرفوض إن لم يشارك."""
    with transaction.atomic():
        entry = _locked_letter(actor, entry_id)
        _require(actor, "correspondence.prepare")
        if entry.status != Status.DRAFT:
            raise ValidationError(_("لا تُقدَّم للاعتماد إلا المسودة."))
        _require_seen(entry, seen_fingerprint)
        _refuse(_content_problem(entry))
        if signatories(Issuer.DIRECTOR).filter(pk__in=_participant_ids(entry)).exists():
            if reviewer is None:
                raise ValidationError({"reviewer": _("شارك مدير القسم في إعداد هذا الكتاب؛ اختر من يراجعه.")})
            if not _is_eligible_reviewer(entry, reviewer):
                raise ValidationError({"reviewer": _reviewer_message()})
        elif reviewer is not None:
            # المراجع يرى الكتاب، فلا تُمنح الرؤية بلا حاجة
            raise ValidationError({"reviewer": _("لا يحتاج هذا الكتاب إلى مراجع.")})
        entry.status = Status.PENDING
        entry.submitted_by, entry.submitted_at = actor, timezone.now()
        entry.review_requested_from, entry.return_reason = reviewer, ""
        entry.save()
        record("outgoing_submitted", entry, actor, ip, reviewer_id=_key(entry.review_requested_from_id))
    return entry


def review(entry_id, *, seen_fingerprint, actor, ip) -> Entry:
    """يثبت مراجعة المحتوى الحالي ببصمته؛ وأي تغيير بعدها يمسحها."""
    with transaction.atomic():
        entry = _locked_letter(actor, entry_id)
        _require(actor, "correspondence.review")
        _require_pending(entry)
        if not _is_eligible_reviewer(entry, actor):
            raise ValidationError(_reviewer_message())
        if entry.reviewed_by_id:
            raise ValidationError(_("رُوجع هذا الكتاب من قبل."))
        _require_seen(entry, seen_fingerprint)
        entry.reviewed_by, entry.reviewed_at = actor, timezone.now()
        entry.review_fingerprint = content_fingerprint(entry)
        entry.save()
        record("outgoing_reviewed", entry, actor, ip, fingerprint=entry.review_fingerprint)
    return entry


def return_to_draft(entry_id, reason, *, actor, ip) -> Entry:
    """يعيد المقدَّم إلى معدّه: للمدير ومعاونه، ولمن يجوز له أن يراجعه."""
    reason = clean_reason(reason, _("سبب الإعادة إلزامي."))
    with transaction.atomic():
        entry = _locked_letter(actor, entry_id)
        if not actor.has_permission("correspondence.approve"):
            _require(actor, "correspondence.review")
            if entry.review_requested_from_id != actor.pk and not _is_eligible_reviewer(entry, actor):
                raise PermissionDenied
        _require_pending(entry)
        _reset_to_draft(entry)
        entry.return_reason = reason
        entry.save()
        record("outgoing_returned", entry, actor, ip, free_text={"reason": reason})
    return entry


def approve(entry_id, *, seen_fingerprint, actor, ip) -> Entry:
    """يعتمد الكتاب بملفه كما هو ويمنحه رقمه وتاريخه، ويجمّد اسم الموقّع ومنصبه؛ أو لا يغيّر شيئاً."""
    with transaction.atomic():
        entry = _locked_letter(actor, entry_id, lock_engagement=True)
        _require(actor, "correspondence.approve")
        _refuse(approval_problem(entry, actor))
        _require_seen(entry, seen_fingerprint)
        damaged = _damaged_file(entry)
        if damaged is None:
            _grant(entry, actor)
            record(
                "outgoing_approved",
                entry,
                actor,
                ip,
                dated_on=entry.dated_on.isoformat(),
                signatory_id=_key(entry.signatory_id),
                reviewed_by=_key(entry.reviewed_by_id),
                fingerprint=content_fingerprint(entry),
            )
        else:
            # تُثبَّت المعاملة بهذا الحدث وحده، ثم يُرفض الاعتماد بعدها
            entry_file, reason = damaged
            files.record_access("correspondence_file_integrity_failed", entry_file, actor=actor, ip=ip, reason=reason)
    if damaged:
        raise ValidationError(_("تعذر الاعتماد: ملف من ملفات الكتاب مفقود أو لا يطابق بصمته المسجّلة. سُجّلت الواقعة؛ أبلغ مدير النظام."))
    return entry


def cancel(entry_id, reason, *, actor, ip) -> Entry:
    """يلغي معتمداً لم يخرج؛ ويبقى قيده ورقمه ولا يُمنح الرقم لغيره."""
    reason = clean_reason(reason, _("سبب الإلغاء إلزامي."))
    with transaction.atomic():
        entry = _locked_letter(actor, entry_id)
        _require(actor, "correspondence.approve")
        _refuse(_head_problem(_current_account(actor)))
        if entry.status != Status.APPROVED:
            raise ValidationError(_("لا يُلغى إلا كتاب معتمد لم تُرفع نسخته الموقّعة."))
        entry.status = Status.CANCELLED
        entry.cancelled_by, entry.cancelled_at, entry.cancelled_reason = actor, timezone.now(), reason
        entry.save()
        record("outgoing_cancelled", entry, actor, ip, free_text={"reason": reason})
    return entry


def attach_signed(entry_id, upload, *, actor, ip, pan_attestation, match_attested, report_version_id=None) -> EntryFile:
    """يرفع نسخة موقّعة لكتاب أو تقرير مرقّم؛ الأولى تجعله صادراً، والأحدث لا تمس ما قبلها."""
    with files.discard_on_failure(), transaction.atomic():
        entry = _locked_letter(actor, entry_id, kinds=SIGNED_KINDS)
        _require_preparer(actor, entry)
        if entry.status not in (Status.APPROVED, Status.ISSUED):
            raise ValidationError(_("لا تُرفع نسخة موقّعة إلا لكتاب معتمد أو صادر."))
        if match_attested is not True:
            raise ValidationError(_("أقرّ بأن النسخة الموقّعة مطابقة للأصل المعتمد وتحمل رقمه الصحيح."))
        version = _printed_version(entry, report_version_id)
        first = entry.status == Status.APPROVED
        if first:
            entry.status = Status.ISSUED
            entry.save()
        row = _store(entry, upload, FileRole.SIGNED, actor, ip, pan_attestation, match_attested=True, report_version=version)
        if first:
            record("outgoing_issued", entry, actor, ip, file_id=str(row.pk))
    return row


def withdraw_file(file_id, reason, *, actor, ip) -> FileWithdrawal:
    """يسحب ملفاً رُفع بالخطأ، لرافعه أو للمدير ومعاونه. سحب ما هو من المحتوى تغيير له."""
    reason = clean_reason(reason, _("سبب سحب الملف إلزامي."))
    with transaction.atomic():
        entry = _locked_letter(actor, get_object_or_404(visible_files(actor), pk=file_id).entry_id)
        # يُقرأ بعد القفل: قد يكون سُحب أثناء الانتظار
        entry_file = _of(entry, get_object_or_404(visible_files(actor), pk=file_id))
        own_upload = entry_file.uploaded_by_id == actor.pk and actor.has_permission("correspondence.prepare")
        if not own_upload and not actor.has_permission("correspondence.approve"):
            raise PermissionDenied
        _refuse(_withdrawal_problem(entry, entry_file))
        if entry_file.role == FileRole.SIGNED:
            return files.withdraw(entry_file, reason, actor=actor, ip=ip)
        was_pending = _content_changed(entry, actor)
        withdrawal = files.withdraw(entry_file, reason, actor=actor, ip=ip)
        changed = "original" if entry_file.role == FileRole.ORIGINAL else "attachments"
        _record_update(entry, actor, ip, was_pending, [changed])
    return withdrawal


def awaiting_signed_copy(entry) -> bool:
    """هل ينتظر المرقّم نسخته الموقّعة؟ والتقرير ينتظر نسخة موقّعة لآخر إصدار منه لا لما قبله."""
    if entry.direction != Direction.OUTGOING or entry.status not in (Status.APPROVED, Status.ISSUED):
        return False
    signed = files.active_files(entry, FileRole.SIGNED)
    if entry.kind == Kind.REPORT:
        latest = _official_versions(entry).order_by("-version_no").first()
        return latest is None or not signed.filter(report_version=latest).exists()
    return not signed.exists()


def content_fingerprint(entry) -> str:
    """بصمة محتوى الكتاب (§5.1) من غير الملفات المسحوبة؛ والأصل مستقل عن المرفقات، فتبديلهما يغيّرها."""
    rows = list(files.active_files(entry).values_list("role", "sha256"))
    content = {
        "addressee": entry.addressee,
        "subject": entry.subject,
        "issuer": entry.issuer,
        "signatory_id": _key(entry.signatory_id),
        "original": next((sha256 for role, sha256 in rows if role == FileRole.ORIGINAL), None),
        "attachments": sorted(sha256 for role, sha256 in rows if role == FileRole.ATTACHMENT),
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def signatories(issuer: int):
    """من يوقّع باسم المُصدِر الآن (§5.3): المدير، أو المعاون، أو مسؤول الشعبة نفسها؛ حسابات فعّالة فقط."""
    users = User.objects.filter(is_active=True, is_deleted=False).order_by("full_name")
    if issuer in ISSUER_TITLE:
        return users.filter(role__code__in=eligible_roles("correspondence.approve"), head_title=ISSUER_TITLE[issuer])
    if issuer in ISSUER_DIVISION:
        return users.filter(role__code__in=DIVISION_HEAD_ROLES, division=ISSUER_DIVISION[issuer])
    return users.none()


def eligible_reviewers(entry):
    """المعاون أو مسؤول شعبة، يملك المراجعة ولم يشارك في الإعداد؛ لا مدير آخر ولا من لم تُحدَّد صفته."""
    return (
        User.objects.filter(users_with_permission_q("correspondence.review"), is_active=True, is_deleted=False)
        .filter(Q(role__code__in=DIVISION_HEAD_ROLES) | Q(head_title=HeadTitle.DEPUTY))
        .exclude(pk__in=_participant_ids(entry))
        .order_by("full_name")
        .distinct()
    )


def approval_problem(entry, user) -> str | None:
    """سبب امتناع اعتماد هذا المستخدم للكتاب الآن (§5.2)، أو None إن جاز. يُقرأ الحساب من القاعدة لا من الجلسة."""
    user = _current_account(user)
    if problem := _head_problem(user):
        return problem
    if entry.kind not in LETTER_KINDS:
        return _("لا يُعتمد هذا القيد من سجل البريد.")
    if entry.status != Status.PENDING:
        return _not_pending_message()
    if user.pk in _participant_ids(entry):
        if user.head_title != HeadTitle.DIRECTOR:
            return _("شاركت في إعداد هذا الكتاب، فلا تعتمده؛ يعتمده مدير القسم.")
        if entry.reviewed_by_id in (None, user.pk):
            return _("شاركت في إعداد هذا الكتاب، فلا تعتمده قبل أن يراجعه غيرك.")
    if entry.reviewed_by_id and entry.review_fingerprint != content_fingerprint(entry):
        return _("تغيّر محتوى الكتاب بعد مراجعته؛ أعده إلى مسودة ليُراجع من جديد.")
    return _content_problem(entry)


def _current_account(user):
    """الحساب كما هو في القاعدة الآن، أو None إن عُطّل أو حُذف."""
    return User.objects.select_related("role").filter(pk=user.pk, is_active=True, is_deleted=False).first()


def _head_problem(user):
    """ما يمنع الحساب من الاعتماد والإلغاء: هما للمدير ومعاونه بصفة محددة."""
    if user is None or not user.has_permission("correspondence.approve"):
        return _("لا تملك صلاحية اعتماد الكتب وإلغائها.")
    if user.head_title not in ISSUER_TITLE.values():
        return _("صفة حسابك غير محددة (مدير القسم أو معاونه)؛ اطلب من مدير التطبيق ضبطها أولاً.")
    return None


def _locked_letter(user, entry_id, *, kinds=LETTER_KINDS, lock_engagement=False):
    """الكتاب المرئي مقفلاً. من يطلب المهمة تُقفل له قبل القيد، حفظاً لترتيب القفل."""
    filters = {"direction": Direction.OUTGOING, "kind__in": kinds}
    engagement_id = None
    if lock_engagement:
        engagement_id = get_object_or_404(visible_entries(user).filter(**filters), pk=entry_id).engagement_id
        # بلا شرط نطاق: صاحب الإجراء يرى الكتاب، ومهمته قد تكون محذوفة منطقياً
        Engagement.objects.select_for_update(of=("self",)).filter(pk=engagement_id).first()
    entry = locked_entry(user, entry_id, **filters)
    if lock_engagement and entry.engagement_id != engagement_id:
        raise ValidationError(_("تغيّرت مهمة الكتاب أثناء الإجراء؛ أعد المحاولة."))
    return entry


def _grant(entry, actor):
    on = today()
    signatory = User.objects.get(pk=entry.signatory_id)
    entry.number = grant_number(Direction.OUTGOING, on)
    entry.year, entry.dated_on = on.year, on
    entry.signatory_name, entry.signatory_title = signatory.full_name, _printed_title(entry.issuer)
    entry.approved_by, entry.approved_at = actor, timezone.now()
    entry.status = Status.APPROVED
    entry.save()


def _printed_title(issuer):
    with translation.override("ar"):  # المنصب المطبوع عربي مهما كانت لغة الواجهة
        label = str(Issuer(issuer).label)
    return label if issuer in ISSUER_TITLE else f"مسؤول {label}"


def _content_changed(entry, actor) -> bool:
    """المسار الوحيد لكل تغيير في المحتوى: يسجّل المشارك ويمسح المراجعة ويعيد إلى مسودة. يعيد: هل كان قيد الاعتماد؟

    يُستدعى قبل حفظ الملفات أو سحبها، لأنها تكتب أحداثاً ولا يُعدَّل صف بعد أول حدث.
    """
    was_pending = entry.status == Status.PENDING
    EntryParticipant.objects.get_or_create(entry=entry, user=actor)
    _reset_to_draft(entry)
    entry.save()
    return was_pending


def _reset_to_draft(entry):
    entry.status = Status.DRAFT
    entry.review_requested_from = entry.reviewed_by = entry.reviewed_at = None
    entry.review_fingerprint = ""


def _apply(entry, data):
    """يضع محتوى النموذج على القيد بعد فحصه؛ وإن لم يُختر موقّع وكان الصالح واحداً أُخذ."""
    for field in TEXT_FIELDS:
        setattr(entry, field, clean_text(data.get(field, getattr(entry, field))))
    entry.issuer = data.get("issuer", entry.issuer)
    errors = {}
    if not entry.addressee:
        errors["addressee"] = _("اكتب الجهة التي يُوجَّه إليها الكتاب.")
    if entry.issuer is None:
        errors["issuer"] = _("اختر المُصدِر.")
    validate_entry(entry, TEXT_FIELDS, errors, exclude=["signatory"])
    available = signatories(entry.issuer)
    chosen = data.get("signatory", entry.signatory)
    if chosen is None:
        only = list(available[:2])
        chosen = only[0] if len(only) == 1 else None
    elif not available.filter(pk=chosen.pk).exists():
        raise ValidationError({"signatory": _unfit_signatory_message()})
    entry.signatory = chosen


def _content_problem(entry):
    """ما يمنع التقديم والاعتماد معاً: غياب الأصل، أو موقّع لا يوقّع الآن باسم المُصدِر."""
    if not files.active_files(entry, FileRole.ORIGINAL).exists():
        return _("لا ملف أصل لهذا الكتاب؛ ارفعه أولاً.")
    available = signatories(entry.issuer)
    if entry.signatory_id and available.filter(pk=entry.signatory_id).exists():
        return None
    if not available.exists():
        return _("لا يوجد حساب فعّال يوقّع باسم هذا المُصدِر؛ راجع مدير التطبيق أو غيّر المُصدِر.")
    return _unfit_signatory_message() if entry.signatory_id else _("لم يُختر موقّع؛ عدّل الكتاب واختره.")


def _withdrawal_problem(entry, entry_file):
    if entry_file.role == FileRole.SIGNED:
        others = files.active_files(entry, FileRole.SIGNED).exclude(pk=entry_file.pk)
        return None if others.exists() else _("هذه آخر نسخة موقّعة لكتاب صادر؛ ارفع بديلها قبل سحبها.")
    if entry.status not in EDITABLE_STATUSES:
        return _numbered_message()
    return None


def _damaged_file(entry):
    """(الملف، رمز السبب) لأول ملف فعّال مفقود أو لا يطابق بصمته، أو None."""
    for row in files.active_files(entry):
        try:
            files.read_verified(row)
        except files.FileIntegrityError as error:
            return _of(entry, row), error.reason
    return None


def _official_versions(entry):
    return entry.report.versions.filter(is_watermarked=False)


def _printed_version(entry, version_id):
    """نسخة التقرير التي طُبعت ووُقّعت؛ إلزامية لقيد التقرير ومرفوضة لغيره."""
    if entry.kind != Kind.REPORT:
        if version_id is None:
            return None
        raise ValidationError(_("هذا الكتاب ليس تقريراً، فلا نسخة تقرير له."))
    try:
        version = _official_versions(entry).filter(pk=version_id).first() if version_id else None
    except ValidationError:  # معرّف ليس UUID
        version = None
    if version is None:
        raise ValidationError(_("حدد نسخة التقرير الرسمية التي وُقّعت."))
    return version


def _store(entry, upload, role, actor, ip, pan_attestation, **extra):
    return files.store_file(entry, upload, role=role, actor=actor, ip=ip, pan_attestation=pan_attestation, **extra)


def _of(entry, entry_file):
    """الملف مع قيده المقفل، فمن تصنيفه الآن يُقرَّر ما يُحجب من الحدث."""
    entry_file.entry = entry
    return entry_file


def _participant_ids(entry):
    return set(entry.participants.values_list("user_id", flat=True))


def _is_eligible_reviewer(entry, user):
    return eligible_reviewers(entry).filter(pk=user.pk).exists()


def _require(user, code):
    if not user.has_permission(code):
        raise PermissionDenied


def _require_preparer(user, entry):
    """المُعدّ أو المدير ومعاونه (§10)، لا كل من يرى الكتاب."""
    _require(user, "correspondence.prepare")
    if not is_preparer(user, entry) and not user.has_permission("correspondence.approve"):
        raise PermissionDenied


def _require_editable(user, entry):
    _require(user, "correspondence.prepare")
    if entry.status not in EDITABLE_STATUSES:
        raise ValidationError(_numbered_message())


def _require_seen(entry, seen_fingerprint):
    if seen_fingerprint != content_fingerprint(entry):
        raise ValidationError(_("تغيّر الكتاب بعد فتح الصفحة؛ أعد فتحها واقرأه قبل المتابعة."))


def _require_pending(entry):
    if entry.status != Status.PENDING:
        raise ValidationError(_not_pending_message())


def _refuse(problem):
    if problem:
        raise ValidationError(problem)


def _not_pending_message():
    return _("هذا الكتاب ليس قيد الاعتماد.")


def _numbered_message():
    return _("اعتُمد هذا الكتاب وأخذ رقمه، فلا يتغير محتواه ولا ملفاته.")


def _unfit_signatory_message():
    return _("الموقّع المختار لا يوقّع الآن باسم هذا المُصدِر؛ اختر غيره.")


def _reviewer_message():
    return _("يراجع الكتاب معاون المدير أو مسؤول شعبة، بحساب فعّال ولم يشارك في إعداده.")


def _key(value):
    return None if value is None else str(value)


def _record_update(entry, actor, ip, was_pending, fields, changes=None):
    record(
        "outgoing_updated",
        entry,
        actor,
        ip,
        free_text={"changes": changes} if changes else None,
        changed_fields=sorted(fields),
        returned_to_draft=was_pending,
    )
