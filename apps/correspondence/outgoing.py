"""دورة كتب الصادر، الجاهز منها والمحرَّر: مسودة، تقديم، مراجعة، إعادة، اعتماد، إلغاء، نسخة موقّعة
(docs/specs/correspondence.md §5 و§7 و§9 و§10). أصل الجاهز ملف مرفوع، وأصل المحرَّر يولَّد من نصه عند اعتماده.

كل إجراء يبدأ من `visible_entries` فالقيد خارج النطاق 404، ويقفل صفوفه كلها قبل أول `record`
بترتيب: المهمة، ثم الوارد المردود عليه، ثم القيد، ثم العدّاد. وتُفحص الصلاحية ثم الحالة على الصف المقفل.
وما يصدر عن صفحة عرضت المحتوى (تعديل، تقديم، مراجعة، اعتماد) يحمل `seen_fingerprint`، بصمة ما رآه المستخدم،
ويُرفض إن غابت أو لم تطابق المحتوى الآن، فلا يُختم ولا يُستبدل ما لم يره. والتقديم والمراجعة والاعتماد وتغيير الرد
تحمل معها `seen_reply`، رمز الوارد المردود عليه وعلامة إغلاقه: ليسا من المحتوى، فلا تشملهما بصمته.
قيد التقرير لا تخدمه هنا إلا `attach_signed`؛ ولبقية الدوال هو غير موجود.
وما تعرضه الصفحة من إجراءات من `allowed_actions` وحدها، وشروطها هي شروط الخدمات نفسها.
"""
import hashlib
import json
from copy import copy

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone, translation
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext as _

from apps.accounts.eligibility import DIVISION_HEAD_ROLES, eligible_roles
from apps.accounts.models import HeadTitle, User, users_with_permission_q
from apps.correspondence import files, incoming
from apps.correspondence.access import visible_entries, visible_files
from apps.correspondence.commissions import locked_starts_first, printed_source
from apps.correspondence.common import (
    card_number_errors,
    changed_links_message,
    clean_reason,
    clean_text,
    field_changes,
    is_preparer,
    locked_engagement,
    locked_entry,
    record,
    refuse_archived,
    reset_to_draft,
    validate_entry,
)
from apps.correspondence.entries import (
    change_levels,
    may_link,
    may_rearchive,
    may_reclassify,
    may_reopen,
    reply_level,
    strictest,
)
from apps.correspondence.gaps import sees_end_sources
from apps.correspondence.letters import LetterContent, LetterPdfError, is_blank, render_letter_pdf
from apps.correspondence.models import (
    COMPOSED_KINDS,
    ISSUER_DIVISION,
    MAX_BODY_LENGTH,
    SIGNABLE_STATUSES,
    Direction,
    Entry,
    EntryFile,
    EntryParticipant,
    FileRole,
    FileWithdrawal,
    Issuer,
    Kind,
    Purpose,
    Status,
    TemplateKey,
    TemplateStatus,
    TemplateVersion,
)
from apps.correspondence.numbering import grant_number, grant_problem, today
from apps.correspondence.templating import (
    REGISTER_FIELDS,
    deferred_names,
    deferred_values,
    engagement_values,
    escape,
    fill_deferring,
    printed_engagement_number,
    unfilled_deferring,
    unfilled_field,
)
from apps.engagements.models import Engagement, EngagementStatus
from apps.notifications.service import correspondence_deleted, notify_correspondence_decided, notify_correspondence_pending

LETTER_KINDS = [Kind.READY, *COMPOSED_KINDS]  # قائمة سماح: نوع يُضاف لاحقاً لا يمر بهذه الدورة حتى يُدرج هنا
SIGNED_KINDS = [*LETTER_KINDS, Kind.REPORT]
EDITABLE_STATUSES = [Status.DRAFT, Status.PENDING]
STALE = "stale"  # رمز خطأ `_require_seen`، ليميّزه العرض فيُبقي ما كتبه المستخدم
TEXT_FIELDS = ("addressee", "subject")
MANUAL_FIELDS = ("manual_reference", "manual_reference_on")  # مرجع كتاب بدء صدر خارج النظام، لكتاب الانتهاء وحده
ISSUER_TITLE = {Issuer.DIRECTOR: HeadTitle.DIRECTOR, Issuer.DEPUTY: HeadTitle.DEPUTY}
REPLACED_REASON = "استُبدل بملف أحدث"  # يُحفظ بالعربية كبقية بيانات القيد
# نص كتاب الإلغاء ثابت بلا قالب، ويعدّله المُعدّ قبل التقديم (§6.3)
CANCELLATION_SUBJECT = "إلغاء مهمة تدقيقية."
CANCELLATION_BODY = (
    "إشارةً إلى كتابنا ذي العدد ({عدد}) بتاريخ ({تاريخ})، نود إعلامكم بإلغاء المهمة التدقيقية ذات الرقم ({رقم_المهمة})."
)


def create_ready(data: dict, upload, *, actor, ip, pan_attestation) -> Entry:
    """ينشئ مسودة صادر جاهز بملفها النهائي، ومن رفعه أول المشاركين في إعدادها."""
    _require(actor, "correspondence.prepare")
    if not upload:
        raise ValidationError({"file": _("ارفع ملف الكتاب النهائي بصيغة PDF.")})
    with files.discard_on_failure(), transaction.atomic():
        entry = _new_draft(Kind.READY, data, actor)
        _store_original(entry, upload, actor, ip, pan_attestation)
        _record_created(entry, actor, ip)
        if entry.reply_to:
            _record_reply(entry, actor, ip, entry.reply_to)
    return entry


def create_general(data: dict, *, actor, ip) -> Entry:
    """ينشئ مسودة كتاب عام بنصه، وكاتبها أول المشاركين في إعدادها."""
    _require(actor, "correspondence.prepare")
    with transaction.atomic():
        entry = _new_draft(Kind.GENERAL, data, actor)
        _record_created(
            entry, actor, ip, kind=entry.kind, purpose=entry.purpose, template_version=_key(entry.template_version_id), by_system=False
        )
        if entry.reply_to:
            _record_reply(entry, actor, ip, entry.reply_to)
    return entry


def draft_start_letter(engagement, *, actor, ip, by_system) -> Entry:
    """مسودة كتاب بدء لمهمة مقفلة، بنص القالب المفعّل. بلا مشاركين: نصها اعتُمد مع قالبها، و`actor` مُنشئها لا كاتبها (§5.2).

    حاجة المهمة إليها يفحصها المستدعي بعد القفل.
    """
    entry = _engagement_letter(engagement, [engagement], actor, kind=Kind.START)
    _fill_from_template(entry)
    return _save_engagement_letter(entry, actor, ip, by_system)


def draft_cancellation_letter(engagement, start, *, actor, ip, by_system) -> Entry:
    """مسودة كتاب إلغاء لمهمة ملغاة وكتاب بدئها المرقّم `start`، وكلاهما مقفل. منه «إلى» والتصنيف والتداول.

    بلا مشاركين كمسودة البدء: نصها ثابت، وليس فيها سبب الإلغاء المسجَّل لأنه داخلي (§6.3).
    """
    values = {
        "عدد": start.reference, "تاريخ": f"{start.dated_on:%Y/%m/%d}", "رقم_المهمة": printed_engagement_number(engagement),
    }
    entry = _engagement_letter(
        engagement,
        [start],
        actor,
        kind=Kind.GENERAL,
        purpose=Purpose.CANCELLATION,
        refers_to=start,
        addressee=escape(start.addressee),
        subject=CANCELLATION_SUBJECT,
        body=fill_deferring(CANCELLATION_BODY, values),
        defers_commission_ref=True,
    )
    _validate_text(entry)
    return _save_engagement_letter(entry, actor, ip, by_system)


def end_sources(engagement, report):
    """شرط مصدري كتاب الانتهاء: كتاب بدء المهمة المرقّم القائم، وقيد التقرير الذي عنه الكتاب. وقد لا يوجد أيهما."""
    start = Q(kind=Kind.START, engagement=engagement, status__in=SIGNABLE_STATUSES)
    return start | Q(kind=Kind.REPORT, report=report) if report else start


def draft_end_letter(engagement, report, sources, *, actor, ip, by_system) -> Entry:
    """مسودة كتاب انتهاء لمهمة مقفلة عن أول تقرير نتائج صدر لها. `sources` ما وُجد من `end_sources` مقفلاً، ومنه التصنيف والتداول.

    بلا مشاركين كمسودة البدء. وحاجة المهمة إليها ورؤية المصدرين يفحصهما المستدعي بعد القفل.
    """
    start = next((row for row in sources if row.kind == Kind.START), None)
    entry = _engagement_letter(
        engagement, sources or [engagement], actor, kind=Kind.END, about_report=report, refers_to=start
    )
    _fill_from_template(entry)
    return _save_engagement_letter(entry, actor, ip, by_system)


def discard_start_draft(entry, *, actor, ip) -> None:
    """يحذف كتاب بدء غير مرقّم، ولو كان قيد الاعتماد، لأن مهمته أُلغيت. المهمة والقيد مقفلان، والحالة فحصها المستدعي."""
    with transaction.atomic():
        _delete(entry)
        record("outgoing_draft_deleted", entry, actor, ip, reason="engagement_cancelled")


def refill(entry_id, *, seen_fingerprint, actor, ip) -> Entry:
    """يعيد ملء مسودة كتاب البدء أو الانتهاء من القالب المفعّل الآن، فيستبدل نصها كله. تغيير محتوى، فصاحبه مشارك في الإعداد.

    وكتاب الانتهاء يأخذ معه كتاب البدء المرقّم الآن مكان المرجع اليدوي أو كتاب أُلغي، ولا يقل عنه تصنيفه.
    """
    with transaction.atomic():
        entry = _locked_letter(actor, entry_id, kinds=[Kind.START, Kind.END], lock_engagement=True, lock_sources=True)
        _require(actor, "correspondence.prepare")
        _require_seen(entry, seen_fingerprint)
        changes = _refill_changes(entry, actor)
        if not changes:
            raise ValidationError(_("نص الكتاب مطابق للقالب الحالي، فلا شيء يُعاد ملؤه."))
        was_pending = _content_changed(entry, actor)
        if entry.refers_to and (level := strictest([entry, entry.refers_to])) != (entry.classification, entry.circulation_scope):
            change_levels([(entry, level, {"follows_start_letter": True})], actor, ip)
        fields = [field.removesuffix("_id") for field in changes]
        _record_update(entry, actor, ip, was_pending, fields)
    return entry


def preview_letter(entry_id, *, actor, ip) -> bytes:
    """PDF الكتاب المحرَّر من نصه المحفوظ بعلامة «مسودة». والمرقّم لا يُولَّد ثانية: يُعرض ملفه المجمّد نفسه."""
    with transaction.atomic():
        entry = _locked_letter(actor, entry_id, kinds=COMPOSED_KINDS)
        if entry.status not in EDITABLE_STATUSES:
            raise ValidationError(_("اعتُمد هذا الكتاب؛ اعرض ملفه المعتمد من ملفات القيد."))
        content = render_letter_pdf(letter_content(entry), draft=True)
        record("letter_previewed", entry, actor, ip)
    return content


def letter_content(entry) -> LetterContent:
    """ما يُطبع من الكتاب المحرَّر: اسم الموقّع ومنصبه المجمَّدان بعد منح الرقم، وقبله ما هما عليه الآن."""
    signatory = entry.signatory.full_name if entry.signatory_id else ""
    return LetterContent(
        addressee=entry.printed_addressee,
        subject=entry.printed_subject,
        body=entry.printed_body,
        signatory_name=entry.signatory_name or signatory,
        signatory_title=entry.signatory_title or printed_title(entry.issuer),
        reference=entry.reference,
        dated_on=entry.dated_on,
    )


def update_draft(entry_id, data: dict, *, seen_fingerprint, actor, ip, upload=None, pan_attestation=False) -> Entry:
    """يعدّل محتوى الكتاب أو يستبدل ملفه، فيعود قيد الاعتماد إلى مسودة. ما غاب من `data` يبقى، والتصنيف والمهمة لا يُعدَّلان هنا."""
    with files.discard_on_failure(), transaction.atomic():
        entry = _locked_letter(actor, entry_id)
        _require_editable(actor, entry)
        _require_seen(entry, seen_fingerprint)
        if upload and entry.is_composed:
            raise ValidationError(_("ملف هذا الكتاب يولّده النظام من نصه عند اعتماده، فلا يُرفع له أصل."))
        old = {field: getattr(entry, field) for field in content_fields(entry)}
        if entry.kind == Kind.END:
            _apply_manual_reference(entry, data, actor)
        _apply(entry, data)
        changes = field_changes(entry, old)
        if not changes and not upload:
            return entry
        was_pending = _content_changed(entry, actor)
        if upload:
            for previous in files.active_files(entry, FileRole.ORIGINAL):
                files.withdraw(_of(entry, previous), REPLACED_REASON, actor=actor, ip=ip)
            _store_original(entry, upload, actor, ip, pan_attestation)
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
        _delete(entry)
        record("outgoing_draft_deleted", entry, actor, ip)


def replyable(user, current_id=None):
    """الوارد الذي يجوز أن يرد عليه كتاب من المستخدم: المرئي له غير المغلق (والمؤرشف مغلق)؛ والمرتبط من قبل يبقى ولو أُغلق."""
    received = visible_entries(user).filter(direction=Direction.INCOMING)
    return received.filter(~Q(status=Status.CLOSED) | Q(pk=current_id))


def set_reply(entry_id, incoming_id, closes, *, seen_reply, actor, ip) -> Entry:
    """يعيّن الوارد الذي يرد عليه الكتاب وهل يُغلقه، أو يفك الربط بـNone. ليس من المحتوى (§5.1): لا مشارك ولا مسح مراجعة.

    والربط بوارد «سري للغاية» يرفع الكتاب، فهو لمن يغيّر تصنيفه وحده.
    ومن حُجب عنه الوارد الحالي لا يُقال له إن للكتاب وارداً: له أن يختار غيره، لا أن يفك ما لا يراه.
    """
    found = get_object_or_404(visible_entries(actor).filter(direction=Direction.OUTGOING, kind__in=LETTER_KINDS), pk=entry_id)
    _require(actor, "correspondence.prepare")
    with transaction.atomic():
        received = _locked_received(actor, incoming_id, current_id=found.reply_to_id)
        entry = _locked_letter(actor, entry_id)
        if entry.reply_to_id != found.reply_to_id:
            raise ValidationError(changed_links_message())
        if entry.status not in EDITABLE_STATUSES:
            raise ValidationError(numbered_message())
        _require_seen_reply(entry, seen_reply)
        removed = None
        if received is None:
            removed = visible_entries(actor).filter(pk=entry.reply_to_id).first() if entry.reply_to_id else None
            if removed is None:
                raise ValidationError({"reply_to": _("اختر الوارد الذي يرد عليه الكتاب.")})
        closes = bool(closes) or received is None
        if (entry.reply_to, entry.closes_transaction) == (received, closes):
            return entry
        level = received and reply_level(received, entry)
        if received and level != entry.classification and not may_reclassify(actor, entry):
            raise ValidationError(
                {"reply_to": _("الوارد المختار «سري للغاية»، والرد عليه يرفع تصنيف هذا الكتاب. اطلب من مُعدّه أو من مدير القسم أن يربطه.")}
            )
        # الارتباط السابق قد يكون محجوباً عن الفاعل: يُسجَّل أنه استُبدل، ظاهراً كان أو محجوباً، بلا معرّفه
        marks = {"removed": True} if removed else {"previous_replaced": True} if entry.reply_to_id not in (None, received.pk) else {}
        entry.reply_to, entry.closes_transaction = received, closes
        if received and level != entry.classification:
            related = {"follows_incoming": True, "related_entry_id": str(received.pk)}
            change_levels([(entry, (level, entry.circulation_scope), related)], actor, ip)
        else:
            entry.save()
        _record_reply(entry, actor, ip, received or removed, **marks)
    return entry


def reply_token(entry) -> str:
    """رمز ما يرد عليه الكتاب الآن وعلامته، لكل كتاب ولو بلا وارد. بمفتاح الخادم ومعرّف الكتاب، فلا يدل على الوارد من لا يراه."""
    value = f"{entry.pk}:{entry.reply_to_id}:{entry.closes_transaction}"
    return salted_hmac("correspondence.reply", value, algorithm="sha256").hexdigest()


def submit(entry_id, *, seen_fingerprint, seen_reply, actor, ip, reviewer=None) -> Entry:
    """يقدّم المسودة للاعتماد؛ والمراجع إلزامي إن شارك المدير في إعدادها، ومرفوض إن لم يشارك."""
    with transaction.atomic():
        entry = _locked_letter(actor, entry_id, lock_engagement=True, lock_received=True)
        _require(actor, "correspondence.prepare")
        if entry.status != Status.DRAFT:
            raise ValidationError(_("لا تُقدَّم للاعتماد إلا المسودة."))
        _require_seen(entry, seen_fingerprint)
        _require_seen_reply(entry, seen_reply)
        _refuse(submit_problem(entry, actor))
        if needs_reviewer(entry):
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
        event = record("outgoing_submitted", entry, actor, ip, reviewer_id=_key(entry.review_requested_from_id))
        notify_correspondence_pending(entry, actor=actor, audit_event=event)
    return entry


def review(entry_id, *, seen_fingerprint, seen_reply, actor, ip) -> Entry:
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
        _require_seen_reply(entry, seen_reply)
        entry.reviewed_by, entry.reviewed_at = actor, timezone.now()
        entry.review_fingerprint = content_fingerprint(entry)
        entry.save()
        event = record("outgoing_reviewed", entry, actor, ip, fingerprint=entry.review_fingerprint)
        notify_correspondence_pending(entry, actor=actor, audit_event=event)
    return entry


def return_to_draft(entry_id, reason, *, actor, ip) -> Entry:
    """يعيد المقدَّم إلى معدّه: للمدير ومعاونه، ولمن يجوز له أن يراجعه."""
    reason = clean_reason(reason, _("سبب الإعادة إلزامي."))
    with transaction.atomic():
        entry = _locked_letter(actor, entry_id)
        if not _may_return(actor, entry):
            raise PermissionDenied
        _require_pending(entry)
        reset_to_draft(entry)
        entry.return_reason = reason
        entry.save()
        event = record("outgoing_returned", entry, actor, ip, free_text={"reason": reason})
        notify_correspondence_decided(entry, actor=actor, audit_event=event)
    return entry


def approve(entry_id, *, seen_fingerprint, seen_reply, actor, ip) -> Entry:
    """يعتمد الكتاب ويمنحه رقمه وتاريخه ويجمّد اسم الموقّع ومنصبه؛ أو لا يغيّر شيئاً. الجاهز بملفه كما هو، والمحرَّر بملف يولَّد الآن."""
    try:
        return _approve(entry_id, seen_fingerprint, seen_reply, actor, ip)
    except LetterPdfError as error:
        raise ValidationError(_("تعذر توليد ملف الكتاب، فلم يُعتمد ولم يُستعمل رقم. أعد المحاولة، وإن تكرر فأبلغ مدير النظام.")) from error


def _approve(entry_id, seen_fingerprint, seen_reply, actor, ip) -> Entry:
    with files.discard_on_failure(), transaction.atomic():
        entry = _locked_letter(actor, entry_id, lock_engagement=True, lock_received=True)
        _require(actor, "correspondence.approve")
        _refuse(approval_problem(entry, actor))
        _require_seen(entry, seen_fingerprint)
        _require_seen_reply(entry, seen_reply)
        damaged = _damaged_file(entry)
        if damaged is None:
            _grant(entry, actor)
            entry.commission_source = printed_source(entry)
            _freeze_text(entry)
            # قبل حفظ الرقم: القاعدة ترفض أصلاً لكتاب مرقّم. والتوليد بطيء، فيسبق أول حدث لأن الحدث يقفل سلسلة التدقيق
            generated = _generate_original(entry, actor) if entry.is_composed else None
            entry.save()
            if generated:
                files.record_access("letter_file_generated", generated, actor=actor, ip=ip, size_bytes=generated.size_bytes)
            event = record(
                "outgoing_approved",
                entry,
                actor,
                ip,
                dated_on=entry.dated_on.isoformat(),
                signatory_id=_key(entry.signatory_id),
                reviewed_by=_key(entry.reviewed_by_id),
                fingerprint=content_fingerprint(entry),
            )
            notify_correspondence_decided(entry, actor=actor, audit_event=event)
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
        entry = _locked_letter(actor, entry_id, lock_engagement=True)
        _require(actor, "correspondence.approve")
        _refuse(cancel_problem(entry, actor))
        entry.status = Status.CANCELLED
        entry.cancelled_by, entry.cancelled_at, entry.cancelled_reason = actor, timezone.now(), reason
        entry.save()
        record("outgoing_cancelled", entry, actor, ip, free_text={"reason": reason})
    return entry


def attach_signed(entry_id, upload, *, actor, ip, pan_attestation, match_attested, report_version_id=None) -> EntryFile:
    """يرفع نسخة موقّعة لكتاب أو تقرير مرقّم؛ الأولى تجعله صادراً، والأحدث لا تمس ما قبلها، وتعيد ما أُعيد فتحه إلى الأرشيف.

    والأولى لرد نهائي تُغلق وارده إن لم يكن مغلقاً، ولو كان محجوباً عن رافعها (§8.2).
    """
    with files.discard_on_failure(), transaction.atomic():
        entry = _locked_letter(actor, entry_id, kinds=SIGNED_KINDS, lock_received=True)
        _require_preparer(actor, entry)
        refuse_archived(entry)
        if entry.status not in SIGNABLE_STATUSES:
            raise ValidationError(_("لا تُرفع نسخة موقّعة إلا لكتاب معتمد أو صادر."))
        if match_attested is not True:
            raise ValidationError(_("أقرّ بأن النسخة الموقّعة مطابقة للأصل المعتمد وتحمل رقمه الصحيح."))
        version = _printed_version(entry, report_version_id)
        first, returns = entry.status == Status.APPROVED, entry.reopened_at is not None and _is_latest(entry, version)
        if first:
            entry.status = Status.ISSUED
        if returns:
            entry.reopened_at = None
        if first or returns:
            entry.save()
        received = entry.reply_to if first and entry.closes_transaction else None
        closes = received is not None and incoming.close_by_reply(received, entry, actor=actor)
        row = _store(entry, upload, FileRole.SIGNED, actor, ip, pan_attestation, match_attested=True, report_version=version)
        if first:
            record("outgoing_issued", entry, actor, ip, file_id=str(row.pk))
        if closes:
            record("incoming_closed", received, actor, ip, free_text={"reason": received.close_reason}, related_entry_id=str(entry.pk))
        if returns:
            record("entry_rearchived", entry, actor, ip, file_id=str(row.pk))
    return row


def withdraw_file(file_id, reason, *, actor, ip) -> FileWithdrawal:
    """يسحب ملفاً رُفع بالخطأ، لرافعه أو للمدير ومعاونه؛ ومن إعادة الفتح للمدير ومعاونه وحدهما. سحب ما هو من المحتوى تغيير له."""
    reason = clean_reason(reason, _("سبب سحب الملف إلزامي."))
    with transaction.atomic():
        found = get_object_or_404(visible_files(actor), pk=file_id)
        entry = _locked_letter(actor, found.entry_id, kinds=_kinds_withdrawing(found.role))
        refuse_archived(entry)
        # يُقرأ بعد القفل: قد يكون سُحب أثناء الانتظار
        entry_file = _of(entry, get_object_or_404(visible_files(actor), pk=file_id))
        if not _may_withdraw(actor, entry, entry_file):
            raise PermissionDenied
        _refuse(_withdrawal_problem(entry, entry_file, files.active_files(entry)))
        if entry_file.role == FileRole.SIGNED:
            return files.withdraw(entry_file, reason, actor=actor, ip=ip)
        was_pending = _content_changed(entry, actor)
        withdrawal = files.withdraw(entry_file, reason, actor=actor, ip=ip)
        changed = "original" if entry_file.role == FileRole.ORIGINAL else "attachments"
        _record_update(entry, actor, ip, was_pending, [changed])
    return withdrawal


def allowed_actions(user, entry) -> dict:
    """ما يُعرض من إجراءات في صفحة الصادر؛ والخدمات أعلاه تعيد الفحص نفسه على الصف المقفل."""
    is_letter = entry.kind in LETTER_KINDS
    prepare = user.has_permission("correspondence.prepare")
    is_draft, is_pending = is_letter and entry.status == Status.DRAFT, is_letter and entry.status == Status.PENDING
    edit = prepare and (is_draft or is_pending)
    return {
        "edit": edit,
        "preview": entry.is_composed and (is_draft or is_pending),
        "refill": _may_refill(entry, user),
        "add_file": edit and files.uploads_open(),
        "delete": is_draft and _prepares(user, entry),
        "submit": is_draft and prepare and submit_problem(entry, user) is None,
        "review": is_pending
        and user.has_permission("correspondence.review")
        and entry.reviewed_by_id is None
        and _is_eligible_reviewer(entry, user),
        "return": is_pending and _may_return(user, entry),
        "approve": is_pending and approval_obstacle(entry, user) is None,
        "cancel": is_letter and cancel_problem(entry, user) is None,
        "sign": entry.kind in SIGNED_KINDS
        and entry.status in SIGNABLE_STATUSES
        and _prepares(user, entry)
        and files.uploads_open()
        and not entry.is_archived,
        "reopen": may_reopen(user, entry),
        "rearchive": may_rearchive(user, entry),
        "reclassify": may_reclassify(user, entry),
        "link": may_link(user, entry),
        "reply": edit,
    }


def withdrawable(user, entry, active) -> list:
    """ما يُعرض سحبه من ملفات القيد الفعّالة `active`، بلا استعلام لكل ملف؛ والخدمة تعيد الفحص على الصف المقفل."""
    if entry.direction != Direction.OUTGOING or entry.is_archived:
        return []
    return [
        row
        for row in active
        if entry.kind in _kinds_withdrawing(row.role)
        and _may_withdraw(user, entry, row)
        and _withdrawal_problem(entry, row, active) is None
    ]


def text_fields(entry) -> tuple:
    return (*TEXT_FIELDS, "body") if entry.is_composed else TEXT_FIELDS


def content_fields(entry) -> tuple:
    """أعمدة المحتوى التي يعيد تغييرها الكتاب إلى مسودة ويمسح مراجعته."""
    composed = ("template_version_id",) if entry.is_composed else ()
    sources = (*MANUAL_FIELDS, "refers_to_id") if entry.kind == Kind.END else ()
    return (*text_fields(entry), "issuer", "signatory_id", *composed, *sources)


def content_fingerprint(entry) -> str:
    """بصمة محتوى الكتاب (§5.1) من غير الملفات المسحوبة؛ والأصل مستقل عن المرفقات، فتبديلهما يغيّرها.

    للمحرَّر نصه كما يُعرض (فتغيّر قيمة حقل بنيوي يغيّرها) ونسخة قالبه بدل الأصل، ولكتاب الانتهاء مرجعه اليدوي.
    ومفاتيح غيره لا تتغير، وإلا بطلت مراجعات قائمة.
    """
    rows = list(files.active_files(entry).values_list("role", "sha256"))
    content = {
        "addressee": entry.printed_addressee,
        "subject": entry.printed_subject,
        "issuer": entry.issuer,
        "signatory_id": _key(entry.signatory_id),
        "attachments": sorted(sha256 for role, sha256 in rows if role == FileRole.ATTACHMENT),
    }
    if entry.is_composed:
        content |= {"body": entry.printed_body, "template_version": _key(entry.template_version_id)}
    else:
        content["original"] = next((sha256 for role, sha256 in rows if role == FileRole.ORIGINAL), None)
    if entry.kind == Kind.END:
        content |= {field: _key(getattr(entry, field)) for field in MANUAL_FIELDS}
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


def needs_reviewer(entry) -> bool:
    """شارك مدير القسم في الإعداد، فلا يُقدَّم الكتاب بلا مراجع (§5.2)."""
    return signatories(Issuer.DIRECTOR).filter(pk__in=_participant_ids(entry)).exists()


def submit_problem(entry, user=None) -> str | None:
    """ما يمنع تقديم المسودة أياً كان مقدّمها، أو None. و`user` لصياغة السبب وحدها: ما حُجب عنه لا يُذكر له."""
    if problem := _content_problem(entry, user):
        return problem
    if needs_reviewer(entry) and not eligible_reviewers(entry).exists():
        return _("شارك مدير القسم في إعداد هذا الكتاب، ولا يوجد من يراجعه: معاون المدير أو مسؤول شعبة، بحساب فعّال ولم يشارك في إعداده.")
    return None


def approval_obstacle(entry, user) -> str | None:
    """كل ما يرفض به `approve` هذا المستخدم الآن: سببه من `approval_problem`، أو سجل لم يُفتتح."""
    return approval_problem(entry, user) or grant_problem(Direction.OUTGOING)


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
    return _content_problem(entry, user)


def cancel_problem(entry, user) -> str | None:
    """سبب امتناع إلغاء هذا المستخدم للكتاب الآن، أو None إن جاز.

    عدد الكتاب المشير لا يصل إلا إلى المدير ومعاونه، وهما يريان السجل كله؛ وغيرهما يتوقف عند الصلاحية.
    """
    if problem := _head_problem(_current_account(user)):
        return problem
    if entry.status != Status.APPROVED:
        return _("لا يُلغى إلا كتاب معتمد لم تُرفع نسخته الموقّعة.")
    if referring := _standing_references(entry).first():
        return _("يشير إلى هذا الكتاب الكتاب المعتمد %(reference)s؛ ألغه أولاً.") % {"reference": referring.reference}
    return None


def _current_account(user):
    """الحساب كما هو في القاعدة الآن، أو None إن عُطّل أو حُذف."""
    return User.objects.select_related("role").filter(pk=user.pk, is_active=True, is_deleted=False).first()


def _head_problem(user):
    """ما يمنع الحساب من الاعتماد والإلغاء: هما للمدير ومعاونه بصفة محددة."""
    if user is None or not user.has_permission("correspondence.approve"):
        return _("لا تملك صلاحية اعتماد الكتب وإلغائها.")
    if user.head_title not in ISSUER_TITLE.values():
        return unset_title_message()
    return None


def unset_title_message():
    return _("صفة حسابك غير محددة (مدير القسم أو معاونه)؛ اطلب من مدير التطبيق ضبطها أولاً.")


def _locked_letter(user, entry_id, *, kinds=LETTER_KINDS, lock_engagement=False, lock_received=False, lock_sources=False):
    """الكتاب المرئي مقفلاً. من يطلب المهمة أو الوارد المردود عليه أو مصدري كتاب الانتهاء تُقفل له قبل القيد، حفظاً لترتيب القفل."""
    filters = {"direction": Direction.OUTGOING, "kind__in": kinds}
    found = received = None
    if lock_engagement or lock_received:
        found = get_object_or_404(visible_entries(user).filter(**filters), pk=entry_id)
    # بلا شرط نطاق: صاحب الإجراء يرى الكتاب، وقد يكون وارده محجوباً عنه أو مهمته محذوفة منطقياً
    if lock_engagement:
        Engagement.objects.select_for_update(of=("self",)).filter(pk=found.engagement_id).first()
    if lock_received and found.reply_to_id:
        received = Entry.objects.select_for_update(of=("self",)).get(pk=found.reply_to_id)
    if lock_sources and found.kind == Kind.END:
        locked_starts_first(end_sources(found.engagement_id, found.about_report_id))
    entry = locked_entry(user, entry_id, **filters)
    if lock_engagement and entry.engagement_id != found.engagement_id:
        raise ValidationError(_("تغيّرت مهمة الكتاب أثناء الإجراء؛ أعد المحاولة."))
    if lock_received:
        if entry.reply_to_id != found.reply_to_id:
            raise ValidationError(changed_links_message())
        entry.reply_to = received  # الصف المقفل نفسه
    return entry


def _locked_received(user, chosen, current_id=None):
    """الوارد المختار مقفلاً، أو None. والرفض واحد للمحجوب والمغلق وما لا وجود له."""
    if chosen is None:
        return None
    chosen_id = getattr(chosen, "pk", chosen)
    try:
        received = replyable(user, current_id).select_for_update(of=("self",)).filter(pk=chosen_id).first()
    except ValidationError:  # معرّف ليس UUID
        received = None
    if received is None:
        raise ValidationError({"reply_to": unknown_received_message()})
    return received


def unknown_received_message():
    return _("الوارد غير موجود أو مغلق أو خارج نطاقك.")


def _new_draft(kind, data, actor):
    """مسودة محفوظة بمحتواها ومشاركها الأول، بلا حدث: لا يُعدَّل صف ولا يُحفظ ملف بقفل بعد أول حدث."""
    entry = Entry(
        direction=Direction.OUTGOING,
        kind=kind,
        status=Status.DRAFT,
        issuer=Issuer.DIRECTOR,
        created_by=actor,
        engagement=locked_engagement(actor, data.get("engagement"), field="engagement"),
        reply_to=_locked_received(actor, data.get("reply_to")),
        classification=data["classification"],
        circulation_scope=data["circulation_scope"],
    )
    if entry.reply_to:
        entry.closes_transaction = data.get("closes_transaction", True)
        entry.classification = reply_level(entry.reply_to, entry)
    _apply(entry, data)
    entry.save()
    EntryParticipant.objects.create(entry=entry, user=actor)
    return entry


def _engagement_letter(engagement, classified_as, actor, **fields):
    """كتاب ينشئه النظام لمهمة، غير محفوظ: باسم مدير القسم، وتصنيفه وتداوله الأشد مما في `classified_as`."""
    classification, circulation_scope = strictest(classified_as)
    return Entry(
        direction=Direction.OUTGOING,
        status=Status.DRAFT,
        issuer=Issuer.DIRECTOR,
        signatory=_sole_signatory(Issuer.DIRECTOR),
        created_by=actor,
        engagement=engagement,
        classification=classification,
        circulation_scope=circulation_scope,
        **fields,
    )


def _save_engagement_letter(entry, actor, ip, by_system):
    with transaction.atomic():
        entry.save()
        _record_created(
            entry, actor, ip, kind=entry.kind, purpose=entry.purpose, template_version=_key(entry.template_version_id), by_system=by_system
        )
    return entry


def _fill_from_template(entry):
    """يضع على كتاب البدء أو الانتهاء نص القالب المفعّل بقيم مهمته، والحقول البنيوية رموزاً تتبع مصادرها حتى الترقيم (§7.3). كل علّة في القالب أو القيم `ValidationError` تُقرأ، لا خطأ خادم.

    والحقل الذي لا يُطبع منه شيء يُقبل هنا: تظهر علّته في صفحة المسودة ويُرفض تقديمها.
    """
    if entry.kind == Kind.END:
        scheduled, unscheduled = TemplateKey.END_SCHEDULED, TemplateKey.END_UNSCHEDULED
        missing = _("لا نسخة مفعّلة من قالب كتاب الانتهاء؛ راجع مدير القسم.")
    else:
        scheduled, unscheduled = TemplateKey.START_SCHEDULED, TemplateKey.START_UNSCHEDULED
        missing = _("لا نسخة مفعّلة من قالب كتاب البدء؛ راجع مدير القسم.")
    key = unscheduled if entry.engagement.is_unscheduled else scheduled
    version = TemplateVersion.objects.filter(template__key=key, status=TemplateStatus.ACTIVE).first()
    if version is None:
        raise ValidationError(missing)
    values = deferred_values(entry) | engagement_values(entry.engagement)
    try:
        for field in text_fields(entry):
            setattr(entry, field, clean_text(fill_deferring(getattr(version, field), values)))
    except KeyError as error:
        raise ValidationError(_("تعذر ملء القالب: لا قيمة للحقل {%(name)s} في هذه المهمة.") % {"name": error.args[0]}) from error
    entry.template_version, entry.defers_commission_ref = version, True
    _validate_text(entry)


def _refill_changes(entry, user) -> dict:
    """يعيد ملء الصف في الذاكرة ويعيد ما تغيّر من محتواه، أو يرفض بالسبب."""
    if entry.status != Status.DRAFT:
        raise ValidationError(_("لا يُعاد ملء إلا المسودة."))
    old, shown = {field: getattr(entry, field) for field in content_fields(entry)}, _printed_copy(entry)
    if entry.kind == Kind.END:
        _refresh_start_letter(entry, user)
    _refuse(_engagement_problem(entry, user))
    _fill_from_template(entry)
    # مسودة أقدم من التأجيل قد يطابق محفوظها محفوظ القالب ويختلف ما يُطبع منه
    printed = field_changes(_printed_copy(entry), {field: getattr(shown, field) for field in text_fields(entry)})
    return printed | field_changes(entry, old)


def _refresh_start_letter(entry, user):
    """كتاب البدء المرقّم الآن مصدراً لكتاب الانتهاء مكان مرجعه اليدوي؛ وإن لم يوجد بقي اليدوي، وزال ما أُلغي فظهر مكانه فراغاً."""
    if not sees_end_sources(user, entry.engagement):
        raise ValidationError(general_refusal_message())
    entry.refers_to = _numbered_start(entry)
    if entry.refers_to:
        entry.manual_reference, entry.manual_reference_on = "", None


def _numbered_start(entry) -> Entry | None:
    """كتاب بدء مهمة هذا الكتاب المعتمد أو الصادر، من الواقع لا مما يراه المستخدم."""
    return Entry.objects.filter(engagement=entry.engagement_id, kind=Kind.START, status__in=SIGNABLE_STATUSES).first()


def _apply_manual_reference(entry, data, user):
    """العدد والتاريخ معاً أو لا شيء، وما دامت المهمة بلا كتاب بدء مرقّم في السجل (§6.2)."""
    number = clean_text(data.get("manual_reference", entry.manual_reference), digits=True)
    on = data.get("manual_reference_on", entry.manual_reference_on)
    if (number, on) == (entry.manual_reference, entry.manual_reference_on):
        return
    _refuse(manual_reference_problem(entry, user))
    entry.manual_reference, entry.manual_reference_on = number, on
    errors = card_number_errors(entry, ["manual_reference"])
    if number and is_blank(number) or bool(number) != bool(on):
        errors["manual_reference_on" if number and not is_blank(number) else "manual_reference"] = _(
            "اكتب عدد كتاب البدء وتاريخه معاً، أو اتركهما فارغين."
        )
    if on and on > today():
        errors["manual_reference_on"] = _("تاريخ كتاب البدء لا يكون في المستقبل.")
    if errors:
        raise ValidationError(errors)


def manual_reference_problem(entry, user) -> str | None:
    """ما يمنع تغيير المرجع اليدوي لكتاب الانتهاء الآن، أو None. والملء يفك الإشارة إلى كتاب بدء أُلغي أولاً."""
    if start := _numbered_start(entry):
        return _other_start_message(entry, start, user)
    return _lost_start_message(entry, user) if entry.refers_to_id else None


def _other_start_message(entry, start, user):
    """للمهمة كتاب بدء مرقّم، فمنه عدده لا من مرجع يدوي. ومن حُجب عنه لا يُقال له إنه موجود."""
    if not visible_entries(user).filter(pk=start.pk).exists():
        return general_refusal_message()
    reason = _("لهذه المهمة كتاب بدء معتمد في السجل، فمنه عدده وتاريخه لا من مرجع يدوي ولا من كتاب سابق.")
    return reason if start.pk == entry.refers_to_id else f"{reason} {_refill_advice(entry, user)}"


def _lost_start_message(entry, user):
    """أُلغي كتاب البدء الذي يشير إليه كتاب الانتهاء. القارئ قد لا يراه، فلا يُسمّى ولا يُذكر عدده."""
    reason = _("الكتاب الذي يشير إليه هذا الكتاب لم يعد ساري العدد، فلا يُقدَّم هذا ولا يُعتمد.")
    return f"{reason} {_refill_advice(entry, user)}"


def _refill_advice(entry, user):
    """الزر يُسمّى حيث يظهر وحده. ومن لا يظهر له لا يُقال له لماذا: قد يكون السبب قيداً محجوباً عنه أو علّة في القالب."""
    if entry.status == Status.PENDING:
        return _("يلزم أن يعود هذا الكتاب إلى مسودة، ثم أن يُعاد ملؤه من القالب الحالي.")
    if _may_refill(entry, user):
        return _("اضغط «أعد الملء من القالب الحالي» في صفحة هذا الكتاب.")
    return _("يلزم أن يُعاد ملؤه من القالب الحالي؛ راجع مدير القسم.")


def general_refusal_message():
    """رفض واحد لما لا يلزم ولما حُجب سببه عن المستخدم، فلا يُستدل به على كتاب."""
    return _("لا يلزم إنشاء كتاب لهذه المهمة الآن.")


def _may_refill(entry, user) -> bool:
    """هل يظهر زر الملء للمستخدم: له أن يعدّ الكتب، والملء يغيّر شيئاً الآن؟ على نسخة من الصف، فلا يمس ما تعرضه الصفحة."""
    if entry.kind not in (Kind.START, Kind.END) or not user.has_permission("correspondence.prepare"):
        return False
    try:
        return bool(_refill_changes(copy(entry), user))
    except ValidationError:
        return False


def _record_created(entry, actor, ip, **detail):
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
        **detail,
    )


def _record_reply(entry, actor, ip, related, **detail):
    """حدث مستقل، ومنه عند الإنشاء، فلا تُحجب تفاصيل الإنشاء عمن يرى الكتاب دون وارده."""
    record(
        "outgoing_reply_set", entry, actor, ip,
        related_entry_id=str(related.pk), closes_transaction=entry.closes_transaction, **detail,
    )


def _standing_references(entry):
    """الكتب المرقّمة غير الملغاة التي تشير إلى هذا الكتاب، فلا يُلغى قبلها (§5.1)."""
    return entry.referring_entries.filter(status__in=SIGNABLE_STATUSES)


def _delete(entry):
    """حذف منطقي لغير المرقّم، ومعه تنبيهاته لأن رابطها يعيد 404 بعده. قبل حدثه."""
    entry.is_deleted = True
    entry.save()
    correspondence_deleted(entry)


def _generate_original(entry, actor):
    content = render_letter_pdf(letter_content(entry), draft=False)
    return files.store_generated(entry, content, filename=f"{entry.safe_name}.pdf", actor=actor)


def _grant(entry, actor):
    """الرقم والتاريخ والموقّع والمعتمد على القيد في الذاكرة؛ يحفظه المستدعي."""
    on = today()
    signatory = User.objects.get(pk=entry.signatory_id)
    entry.number = grant_number(Direction.OUTGOING, on)
    entry.year, entry.dated_on = on.year, on
    entry.signatory_name, entry.signatory_title = signatory.full_name, printed_title(entry.issuer)
    entry.approved_by, entry.approved_at = actor, timezone.now()
    entry.status = Status.APPROVED


def printed_title(issuer):
    with translation.override("ar"):  # المنصب المطبوع عربي مهما كانت لغة الواجهة
        label = str(Issuer(issuer).label)
    return label if issuer in ISSUER_TITLE else f"مسؤول {label}"


def _content_changed(entry, actor) -> bool:
    """المسار الوحيد لكل تغيير في المحتوى: يسجّل المشارك ويمسح المراجعة ويعيد إلى مسودة. يعيد: هل كان قيد الاعتماد؟

    يُستدعى قبل حفظ الملفات أو سحبها، لأنها تكتب أحداثاً ولا يُعدَّل صف بعد أول حدث.
    """
    was_pending = entry.status == Status.PENDING
    EntryParticipant.objects.get_or_create(entry=entry, user=actor)
    reset_to_draft(entry)
    entry.save()
    return was_pending


def _freeze_text(entry):
    """يثبّت في الصف ما يُعرض منه الآن: الحقول البنيوية وأقواس القيم. وبعده يُقرأ النص كما هو."""
    entry.addressee, entry.subject, entry.body = entry.printed_addressee, entry.printed_subject, entry.printed_body
    entry.defers_commission_ref = False


def _printed_copy(entry):
    """نسخة من القيد نصها ما يُطبع، لفحصه دون مس الصف."""
    printed = copy(entry)
    _freeze_text(printed)
    return printed


def _validate_text(entry, errors=None):
    """يرفض ما لا يقبله العمود، ورقم بطاقة في المحفوظ أو فيما يُطبع منه."""
    fields = text_fields(entry)
    errors = {**card_number_errors(_printed_copy(entry), fields), **(errors or {})}
    validate_entry(entry, fields, errors, exclude=["signatory"])


def _apply(entry, data):
    """يضع محتوى النموذج على القيد بعد فحصه؛ وإن لم يُختر موقّع وكان الصالح واحداً أُخذ."""
    fields = text_fields(entry)
    for field in fields:
        setattr(entry, field, clean_text(data.get(field, getattr(entry, field))))
    entry.body = entry.body.replace("\r\n", "\n")  # أسطر المتصفح
    entry.issuer = data.get("issuer", entry.issuer)
    errors = empty_text_errors(_printed_copy(entry)) if entry.is_composed else {}
    if not entry.addressee:
        errors["addressee"] = _empty_addressee_message()
    if entry.issuer is None:
        errors["issuer"] = _("اختر المُصدِر.")
    elif entry.is_about_engagement and entry.issuer != Issuer.DIRECTOR:
        errors["issuer"] = _("كتب بدء المهمة وانتهائها وإلغائها تصدر باسم مدير القسم.")
    _validate_text(entry, errors)
    available = signatories(entry.issuer)
    chosen = data.get("signatory", entry.signatory)
    if chosen is None:
        chosen = _sole_signatory(entry.issuer)
    elif not available.filter(pk=chosen.pk).exists():
        raise ValidationError({"signatory": _unfit_signatory_message()})
    entry.signatory = chosen


def _sole_signatory(issuer):
    """الموقّع باسم المُصدِر إن كان واحداً لا غير، وإلا فالاختيار للمُعدّ."""
    only = list(signatories(issuer)[:2])
    return only[0] if len(only) == 1 else None


def _engagement_problem(entry, user) -> str | None:
    """كتاب البدء لمهمة بدأت وما زالت قائمة (§6.1)، وكتاب الإلغاء لمهمة ملغاة كتاب بدئها قائم (§6.3)، وكتاب الانتهاء
    يشير إلى كتاب البدء القائم في السجل إن وُجد (§6.2).

    يُستدعى بعد قفل المهمة، وإلغاء كتاب البدء يقفلها أيضاً، فلا يتغير أحدهما بعد الفحص.
    """
    if not entry.is_about_engagement:
        return None
    engagement = entry.engagement
    if engagement.is_deleted:
        return _("حُذفت مهمة هذا الكتاب، فلا يُقدَّم ولا يُعتمد.")
    if entry.kind == Kind.END:
        start = _numbered_start(entry)
        if start and start.pk != entry.refers_to_id:
            return _other_start_message(entry, start, user)
        return _lost_start_message(entry, user) if entry.refers_to_id and start is None else None
    if entry.purpose == Purpose.CANCELLATION:
        if engagement.status != EngagementStatus.CANCELLED:
            return _("مهمة هذا الكتاب غير ملغاة، فلا يُقدَّم ولا يُعتمد.")
        if entry.refers_to.status not in SIGNABLE_STATUSES:
            # القارئ قد لا يرى كتاب البدء، فلا يُسمّى ولا يُذكر عدده
            return _(
                "الكتاب الذي يشير إليه هذا الكتاب لم يعد ساري العدد، فلا يُقدَّم هذا ولا يُعتمد. أعده إلى مسودة إن كان قيد الاعتماد، ثم احذفه أو اطلب من المدير حذفه."
            )
        return None
    if engagement.status == EngagementStatus.CANCELLED:
        return _("أُلغيت مهمة هذا الكتاب، فلا يُقدَّم ولا يُعتمد.")
    if engagement.started_at is None:
        return _("لم تبدأ مهمة هذا الكتاب بعد، فلا يُقدَّم ولا يُعتمد.")
    return None


def _content_problem(entry, user=None):
    """ما يمنع التقديم والاعتماد معاً: مهمة كتاب البدء أو الانتهاء أو الإلغاء، أو غياب الأصل، أو حقل فارغ أو رمز قالب لم يُملأ أو رقم بطاقة في نص المحرَّر، أو موقّع لا يوقّع الآن باسم المُصدِر."""
    if problem := _engagement_problem(entry, user):
        return problem
    if entry.is_composed:
        printed = _printed_copy(entry)
        if problems := empty_text_errors(printed) or card_number_errors(printed, text_fields(entry)) or _long_text_errors(printed):
            return next(iter(problems.values()))
        texts = [getattr(entry, field) for field in text_fields(entry)]
        if entry.kind == Kind.END and (removed := _removed_field(texts)):
            if not _may_refill(entry, user):
                return _("حُذف من نص الكتاب الحقل {%(name)s} أو كُتب مكانه نص آخر. أعده إلى موضعه بقوسيه.") % {"name": removed}
            return _("حُذف من نص الكتاب الحقل {%(name)s} أو كُتب مكانه نص آخر. أعده إلى موضعه بقوسيه، أو اضغط «أعد الملء من القالب الحالي».") % {
                "name": removed
            }
        name = unfilled_deferring(texts, deferred_values(entry)) if entry.defers_commission_ref else unfilled_field(texts)
        if entry.kind == Kind.END and name in REGISTER_FIELDS[:2]:
            return _("لا كتاب بدء معتمداً في السجل لهذه المهمة، فبقي الحقل {%(name)s} بلا قيمة. عدّل الكتاب واكتب عدد كتاب البدء وتاريخه في «كتاب بدء خارج النظام».") % {
                "name": name
            }
        if name:
            return _("بقي في الكتاب الحقل {%(name)s} بلا قيمة. عدّل الكتاب واكتب القيمة مكانه أو احذفه.") % {"name": name}
    elif not files.active_files(entry, FileRole.ORIGINAL).exists():
        return _("لا ملف أصل لهذا الكتاب؛ ارفعه أولاً.")
    available = signatories(entry.issuer)
    if entry.signatory_id and available.filter(pk=entry.signatory_id).exists():
        return None
    if not available.exists():
        return _("لا يوجد حساب فعّال يوقّع باسم هذا المُصدِر؛ راجع مدير التطبيق أو غيّر المُصدِر.")
    return _unfit_signatory_message() if entry.signatory_id else _("لم يُختر موقّع؛ عدّل الكتاب واختره.")


def _removed_field(texts) -> str | None:
    """أول ما غاب من نص كتاب الانتهاء من عددي كتاب البدء والتقرير وتاريخيهما: قيمها من السجل، فلا تُكتب باليد في النص."""
    kept = set().union(*map(deferred_names, texts))
    return next((name for name in REGISTER_FIELDS if name not in kept), None)


def _kinds_withdrawing(role):
    """قيد التقرير لا يحمل إلا نسخه الموقّعة؛ وما سواها من ملفات الكتب وحدها."""
    return SIGNED_KINDS if role == FileRole.SIGNED else LETTER_KINDS


def _withdrawal_problem(entry, entry_file, active):
    if entry_file.role == FileRole.SIGNED:
        # لكل نسخة من التقرير نسختها الموقّعة الباقية (§12.1)؛ والكتاب بلا نسخ تقرير فكلها سواء
        if any(
            row.role == FileRole.SIGNED and row.pk != entry_file.pk and row.report_version_id == entry_file.report_version_id
            for row in active
        ):
            return None
        if entry.kind == Kind.REPORT:
            return _("هذه آخر نسخة موقّعة لهذه النسخة من التقرير؛ ارفع بديلها قبل سحبها.")
        return _("هذه آخر نسخة موقّعة لكتاب صادر؛ ارفع بديلها قبل سحبها.")
    if entry.status not in EDITABLE_STATUSES:
        return numbered_message()
    return None


def _damaged_file(entry):
    """(الملف، رمز السبب) لأول ملف فعّال مفقود أو لا يطابق بصمته، أو None."""
    for row in files.active_files(entry):
        try:
            files.read_verified(row)
        except files.FileIntegrityError as error:
            return _of(entry, row), error.reason
    return None


def official_versions(entry):
    """نسخ تقرير القيد الصالحة للتوقيع: بلا علامة مائية."""
    return entry.report.versions.filter(is_watermarked=False)


def _printed_version(entry, version_id):
    """نسخة التقرير التي طُبعت ووُقّعت؛ إلزامية لقيد التقرير ومرفوضة لغيره."""
    if entry.kind != Kind.REPORT:
        if version_id is None:
            return None
        raise ValidationError(_("هذا الكتاب ليس تقريراً، فلا نسخة تقرير له."))
    try:
        version = official_versions(entry).filter(pk=version_id).first() if version_id else None
    except ValidationError:  # معرّف ليس UUID
        version = None
    if version is None:
        raise ValidationError(_("حدد نسخة التقرير الرسمية التي وُقّعت."))
    return version


def _is_latest(entry, version) -> bool:
    """نسخة كتاب، أو نسخة آخر إصدار من التقرير؛ وما قبله لا يُتم القيد."""
    return version is None or not official_versions(entry).filter(version_no__gt=version.version_no).exists()


def _store(entry, upload, role, actor, ip, pan_attestation, **extra):
    return files.store_file(entry, upload, role=role, actor=actor, ip=ip, pan_attestation=pan_attestation, **extra)


def _store_original(entry, upload, actor, ip, pan_attestation):
    """الأصل من نموذج فيه حقول غيره، فيُسمّى حقل خطئه."""
    try:
        return _store(entry, upload, FileRole.ORIGINAL, actor, ip, pan_attestation)
    except ValidationError as error:
        raise ValidationError({"file": error.messages}) from error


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


def _prepares(user, entry) -> bool:
    """المُعدّ أو المدير ومعاونه (§10)، لا كل من يرى الكتاب."""
    return user.has_permission("correspondence.prepare") and (
        user.has_permission("correspondence.approve") or is_preparer(user, entry)
    )


def _may_return(user, entry) -> bool:
    """المدير ومعاونه، ومن يجوز له أن يراجعه أو طُلبت منه مراجعته."""
    if user.has_permission("correspondence.approve"):
        return True
    return user.has_permission("correspondence.review") and (
        entry.review_requested_from_id == user.pk or _is_eligible_reviewer(entry, user)
    )


def _may_withdraw(user, entry, entry_file) -> bool:
    """الرافع ما لم يُعَد فتح القيد، والمدير ومعاونه (§9)."""
    own_upload = entry_file.uploaded_by_id == user.pk and user.has_permission("correspondence.prepare")
    own_upload = own_upload and not entry.was_closed
    return own_upload or user.has_permission("correspondence.approve")


def _require_preparer(user, entry):
    if not _prepares(user, entry):
        raise PermissionDenied


def _require_editable(user, entry):
    _require(user, "correspondence.prepare")
    if entry.status not in EDITABLE_STATUSES:
        raise ValidationError(numbered_message())


def _require_seen(entry, seen_fingerprint):
    if seen_fingerprint != content_fingerprint(entry):
        raise ValidationError(_stale_message(), code=STALE)


def _require_seen_reply(entry, seen_reply):
    """رمز الخطأ ورسالته لتغيّر المحتوى نفسهما: من حُجب عنه الوارد لا يُقال له إن الذي تغيّر هو الرد."""
    if not constant_time_compare(seen_reply or "", reply_token(entry)):
        raise ValidationError(_stale_message(), code=STALE)


def _stale_message():
    return _("تغيّر الكتاب بعد فتح الصفحة؛ أعد فتحها واقرأه قبل المتابعة.")


def _require_pending(entry):
    if entry.status != Status.PENDING:
        raise ValidationError(_not_pending_message())


def _refuse(problem):
    if problem:
        raise ValidationError(problem)


def _not_pending_message():
    return _("هذا الكتاب ليس قيد الاعتماد.")


def numbered_message():
    """لماذا لا يُعدَّل كتاب معتمد أو ما بعده."""
    return _("اعتُمد هذا الكتاب وأخذ رقمه، فلا يتغير محتواه ولا ملفاته.")


def _empty_addressee_message():
    return _("اكتب الجهة التي يُوجَّه إليها الكتاب.")


def empty_text_errors(entry) -> dict:
    """{الحقل: الرسالة} لكل حقل من نص المحرَّر أو نسخة القالب لا يُطبع منه شيء، وإلا خرجت ورقة فارغة برقم رسمي."""
    messages = {
        "addressee": _empty_addressee_message(),
        "subject": _("اكتب موضوع الكتاب."),
        "body": _("اكتب نص الكتاب."),
    }
    return {field: message for field, message in messages.items() if is_blank(getattr(entry, field))}


def _long_text_errors(printed) -> dict:
    """ما طال بقيمة حقل بنيوي عن عموده، فلا يتسع له عند الترقيم."""
    limits = {field: Entry._meta.get_field(field).max_length for field in TEXT_FIELDS} | {"body": MAX_BODY_LENGTH}
    message = _("صار نص في الكتاب أطول من حده بعد ملء حقوله. اختصر النص أو القيمة التي تملأ الحقل.")
    return {field: message for field, limit in limits.items() if len(getattr(printed, field)) > limit}


def _unfit_signatory_message():
    return _("الموقّع المختار لا يوقّع الآن باسم هذا المُصدِر؛ اختر غيره.")


def _reviewer_message():
    return _("يراجع الكتاب معاون المدير أو مسؤول شعبة، بحساب فعّال ولم يشارك في إعداده.")


def _key(value):
    return None if value is None else str(value)


def _record_update(entry, actor, ip, was_pending, fields, changes=None):
    """اسم كل حقل تغيّر، والقديم والجديد لغير نص الكتاب: نصه لا يدخل السجل أياً كان التصنيف."""
    changes = {field: values for field, values in (changes or {}).items() if field != "body"}
    record(
        "outgoing_updated",
        entry,
        actor,
        ip,
        free_text={"changes": changes} if changes else None,
        changed_fields=sorted(fields),
        returned_to_draft=was_pending,
    )
