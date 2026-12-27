"""تسجيل الوارد وتعديله وإغلاقه وملفاته (docs/specs/correspondence.md §8.1 و§8.2 و§9 و§10).

كل إجراء يبدأ من `visible_entries` فالقيد خارج النطاق 404، ويقفل صفوفه كلها قبل أول `record`
بترتيب: المهمة، ثم القيد، ثم العدّاد. وتُعاد قراءة القيد بعد قفله، فالصلاحية تُفحص على حالته الآن.
"""
import hashlib
import json
import os

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.correspondence import files
from apps.correspondence.access import can_edit_record, is_current_assignee, visible_entries, visible_files
from apps.correspondence.common import (
    clean_reason,
    clean_text,
    field_changes,
    locked_engagement,
    locked_entry,
    record,
    refuse_archived,
    validate_entry,
)
from apps.correspondence.entries import may_link, may_reclassify, may_reopen
from apps.correspondence.models import (
    Direction,
    Entry,
    EntryFile,
    FileRole,
    FileWithdrawal,
    Kind,
    PartyType,
    Status,
)
from apps.correspondence.numbering import grant_number, today
from apps.correspondence.referrals import can_refer
from apps.universe.models import AuditableEntity

REPLIED_REASON = "صدر رد نهائي"  # محايد: عدد الرد يُعرض لمن يراه وحده (§10)
KEEPING_REASON = "للحفظ والعلم"  # سبب الإغلاق الجاهز (§8.2)؛ يُحفظ بالعربية كبقية بيانات القيد

TEXT_FIELDS = ("party_unit", "their_number", "subject", "notes", "no_file_reason")
EDITABLE_FIELDS = ("party_type", "party_entity", "party_name", *TEXT_FIELDS, "their_date", "received_on", "received_via")
FIXED_PARTIES = (PartyType.SHRINE, PartyType.CENTRAL_BANK)


def register_incoming(data: dict, uploads: list, *, actor, ip, pan_attestation) -> Entry:
    """يسجّل وارداً ويمنحه رقمه مع ملفاته، أو لا يحفظ شيئاً."""
    if not actor.has_permission("correspondence.register"):
        raise PermissionDenied
    on = today()
    with files.discard_on_failure(), transaction.atomic():
        engagement = locked_engagement(actor, data.get("engagement"), field="engagement")
        entry = Entry(
            direction=Direction.INCOMING,
            kind=Kind.INCOMING,
            status=Status.REGISTERED,
            created_by=actor,
            engagement=engagement,
            classification=data["classification"],
            circulation_scope=data["circulation_scope"],
        )
        _apply(entry, data, on)
        if not uploads and not entry.no_file_reason:
            raise ValidationError({"no_file_reason": _("أرفق ملفاً، أو اذكر سبب غيابه ومكان الأصل.")})
        entry.number = grant_number(Direction.INCOMING, on)
        entry.year, entry.dated_on = on.year, on
        entry.save()
        for uploaded in uploads:
            try:
                _store(entry, uploaded, actor=actor, ip=ip, pan_attestation=pan_attestation)
            except ValidationError as error:
                raise ValidationError({"files": [f"{uploaded.name}: {message}" for message in error.messages]}) from error
        with transaction.atomic():
            record(
                "incoming_registered",
                entry,
                actor,
                ip,
                free_text={"party_type": entry.party_type},
                received_on=entry.received_on.isoformat(),
                received_via=entry.received_via,
                classification=entry.classification,
                circulation_scope=entry.circulation_scope,
                engagement_id=str(engagement.pk) if engagement else None,
                files=len(uploads),
            )
    return entry


def update_incoming(entry_id, data: dict, *, actor, ip) -> Entry:
    """يعدّل بيانات القيد. التصنيف والمهمة لهما `reclassify` و`link_engagement` بصلاحيتيهما."""
    with transaction.atomic():
        entry = _locked_entry(actor, entry_id)
        _require_edit(actor, entry)
        old = {field: getattr(entry, field) for field in EDITABLE_FIELDS}
        _apply(entry, data, today())
        if not entry.no_file_reason and not files.active_files(entry).exists():
            raise ValidationError({"no_file_reason": _("لا ملف في هذا القيد؛ اذكر سبب غيابه ومكان الأصل.")})
        changes = field_changes(entry, old)
        if changes:
            entry.save()
            _record_changes(entry, changes, actor, ip)
    return entry


def close_incoming(entry_id, reason: str, *, actor, ip) -> Entry:
    reason = clean_reason(reason, _("سبب الإغلاق إلزامي."))
    with transaction.atomic():
        entry = _locked_entry(actor, entry_id)
        if not _may_close(actor, entry):
            raise PermissionDenied
        if entry.status == Status.CLOSED:
            raise ValidationError(_("هذا القيد مغلق."))
        _close(entry, actor, reason)
        record("incoming_closed", entry, actor, ip, free_text={"reason": reason})
    return entry


def close_by_reply(entry, reply, *, actor) -> bool:
    """يُغلق وارداً مقفلاً برده النهائي الذي حُفظ صادراً، أو لا يمسه إن كان مغلقاً. والحدث على المستدعي بعد حفظ صفوفه كلها."""
    if entry.status == Status.CLOSED:
        return False
    _close(entry, actor, REPLIED_REASON, reply)
    return True


def _close(entry, actor, reason, reply=None):
    entry.status = Status.CLOSED
    entry.closed_by, entry.closed_at, entry.close_reason, entry.closed_by_reply = actor, timezone.now(), reason, reply
    entry.reopened_at = None
    entry.save()


def add_file(entry_id, upload, *, actor, ip, pan_attestation) -> EntryFile:
    with files.discard_on_failure(), transaction.atomic():
        entry = _locked_entry(actor, entry_id)
        _require_edit(actor, entry)
        return _store(entry, upload, actor=actor, ip=ip, pan_attestation=pan_attestation)


def withdraw_file(file_id, reason, *, actor, ip, no_file_reason="") -> FileWithdrawal:
    """يسحب ملفاً مرفوعاً بالخطأ؛ وسحب آخر ملف يوجب سبب غيابه."""
    reason = clean_reason(reason, _("سبب سحب الملف إلزامي."))
    with transaction.atomic():
        entry = _locked_entry(actor, get_object_or_404(visible_files(actor), pk=file_id).entry_id)
        refuse_archived(entry)
        # يُقرأ بعد القفل: قد يكون سُحب، أو تغيّر تصنيف قيده، أثناء الانتظار
        entry_file = get_object_or_404(visible_files(actor), pk=file_id)
        entry_file.entry = entry
        if not _may_withdraw(actor, entry, entry_file):
            raise PermissionDenied
        changes = {}
        if not files.active_files(entry).exclude(pk=entry_file.pk).exists():
            missing = clean_reason(no_file_reason, _("هذا آخر ملف في القيد؛ اذكر سبب غياب الملف ومكان الأصل."))
            if missing != entry.no_file_reason:
                changes["no_file_reason"] = [entry.no_file_reason, missing]
                entry.no_file_reason = missing
                entry.save()
        withdrawal = files.withdraw(entry_file, reason, actor=actor, ip=ip)
        if changes:
            _record_changes(entry, changes, actor, ip)
    return withdrawal


def withdrawable(user, entry, active) -> list:
    """ما يُعرض سحبه من ملفات القيد الفعّالة `active`، بلا استعلام لكل ملف؛ والخدمة تعيد الفحص على الصف المقفل."""
    if entry.direction != Direction.INCOMING or entry.is_archived:
        return []
    return [row for row in active if _may_withdraw(user, entry, row)]


def _may_withdraw(user, entry, entry_file) -> bool:
    """الرافع قبل أول إحالة أو إغلاق، والمدير ومعاونه بعدهما أيضاً (§9)."""
    own_upload = entry_file.uploaded_by_id == user.pk and not entry.left_registrar
    return own_upload or user.has_permission("correspondence.approve")


def _may_close(user, entry) -> bool:
    """من يملك الإحالة، ومن أُحيل إليه الآن (§8.2)."""
    return user.has_permission("correspondence.refer") or is_current_assignee(user, entry)


def allowed_actions(user, entry) -> dict:
    """ما يُعرض من إجراءات في صفحة الوارد؛ والخدمات أعلاه تعيد الفحص على الصف المقفل. وللصادر `outgoing.allowed_actions`."""
    edit = can_edit_record(user, entry)
    return {
        "edit": edit,
        "add_file": edit and files.uploads_open(),
        "refer": can_refer(user, entry),
        "close": entry.status != Status.CLOSED and _may_close(user, entry),
        "reply": entry.status != Status.CLOSED and user.has_permission("correspondence.prepare"),
        "reopen": may_reopen(user, entry),
        "reclassify": may_reclassify(user, entry),
        "link": may_link(user, entry),
    }


def raisable(values, current):
    """من المستوى الحالي فأشد: ما يجوز لمن لا يملك الخفض."""
    return values[values.index(current) :]


def letter_key(data) -> str:
    """بصمة ما يُقارن في المكرر (الجهة ورقم كتابهم وتاريخه)، ليخص تأكيد «ليس مكرراً» الكتاب الذي حُذّر منه وحده."""
    entity, name = _party(data)
    number = clean_text(data.get("their_number"), digits=True)
    compared = [data.get("party_type"), entity and entity.pk, name.casefold(), number.casefold(), data.get("their_date")]
    return hashlib.sha256(json.dumps(compared, default=str).encode()).hexdigest()


def possible_duplicates(user, data):
    """قيود سابقة بالجهة ورقم كتابهم وتاريخه نفسها، ضمن ما يراه المستخدم وحده كي لا يكشف التحذير غيرها.

    الكتاب بلا رقم لا يُقارن: تطابق الجهة وحدها ليس تكراراً.
    """
    number = clean_text(data.get("their_number"), digits=True)
    if not number or data.get("party_type") not in PartyType.values:
        return Entry.objects.none()
    entity, name = _party(data)
    return visible_entries(user).filter(
        direction=Direction.INCOMING,
        party_type=data["party_type"],
        party_entity=entity,
        **({} if entity else {"party_name__iexact": name}),
        their_number__iexact=number,
        their_date=data.get("their_date"),
    )


def _locked_entry(user, entry_id):
    return locked_entry(user, entry_id, direction=Direction.INCOMING)


def _require_edit(user, entry):
    refuse_archived(entry)
    if not can_edit_record(user, entry):
        raise PermissionDenied


def _store(entry, uploaded, *, actor, ip, pan_attestation):
    is_pdf = os.path.splitext(uploaded.name)[1].lower() in files.PDF_EXTENSIONS
    return files.store_file(
        entry,
        uploaded,
        role=FileRole.ORIGINAL if is_pdf else FileRole.ATTACHMENT,
        actor=actor,
        ip=ip,
        pan_attestation=pan_attestation,
    )


def _apply(entry, data, on):
    """يضع بيانات النموذج على القيد بعد فحصها؛ الأخطاء كلها معاً وباسم حقلها."""
    errors = {}
    current_entity = entry.party_entity_id
    for field in TEXT_FIELDS:
        setattr(entry, field, clean_text(data.get(field, getattr(entry, field)), digits=field == "their_number"))
    entry.their_date, entry.received_on = data.get("their_date"), data.get("received_on")
    entry.received_via, entry.party_type = data.get("received_via") or "", data.get("party_type") or ""
    entry.party_entity, entry.party_name = _party(data)
    entity = entry.party_entity
    if entry.party_type == PartyType.INTERNAL:
        # كيان عُطّل بعد التسجيل لا يمنع تعديل بقية بيانات قيده
        usable = AuditableEntity.objects.filter(is_active=True, is_deleted=False)
        if entity is None or (entity.pk != current_entity and not usable.filter(pk=entity.pk).exists()):
            errors["party_entity"] = _("اختر الجهة الداخلية من القائمة.")
    elif entry.party_type == PartyType.EXTERNAL and not entry.party_name:
        errors["party_name"] = _("اكتب اسم الجهة الخارجية.")
    if not entry.party_type:
        errors["party_type"] = _("اختر نوع الجهة.")
    if not entry.received_via:
        errors["received_via"] = _("اختر طريقة الوصول.")
    if entry.received_on is None:
        errors["received_on"] = _("تاريخ الاستلام إلزامي.")
    elif entry.received_on > on:
        errors["received_on"] = _("تاريخ الاستلام لا يكون في المستقبل.")
    validate_entry(entry, (*TEXT_FIELDS, "party_name"), errors, exclude=["party_entity"])


def _party(data):
    """(الكيان، الاسم) بحسب نوع الجهة؛ ما كُتب في حقل لا يخص النوع يُهمل."""
    party_type = data.get("party_type")
    if party_type == PartyType.INTERNAL:
        entity = data.get("party_entity")
        return entity, entity.name_ar if entity else ""
    if party_type in FIXED_PARTIES:
        with translation.override("ar"):  # الاسم الرسمي عربي مهما كانت لغة الواجهة
            return None, str(PartyType(party_type).label)
    return None, clean_text(data.get("party_name"))


def _record_changes(entry, changes, actor, ip):
    with transaction.atomic():
        record("incoming_updated", entry, actor, ip, free_text={"changes": changes}, changed_fields=sorted(changes))
