"""نسخ قوالب الكتب: مسودة، ثم معاينة، ثم تفعيل يؤرشف السابقة، أو إهمال (docs/specs/correspondence.md §7.4).

كل خدمة تقفل صف القالب ثم تعيد قراءة النسخة، وتكتب صفوفها كلها قبل حدثها.
من أنشأ النسخة أو عدّلها لا يفعّلها: المدير يعتمد المسودة التلقائية مباشرة لأن غيره اعتمد قالبها.
والحدث يحمل أسماء الحقول لا نصها. وما تعرضه الصفحة من إجراءات من `allowed_actions` وحدها.
"""
import hashlib
import json

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import User, users_with_permission_q
from apps.auditlog import service as auditlog
from apps.correspondence.common import clean_text
from apps.correspondence.letters import LetterContent, render_letter_pdf
from apps.correspondence.models import Issuer, LetterTemplate, TemplateEditor, TemplateStatus, TemplateVersion
from apps.correspondence.outgoing import STALE, empty_text_errors, printed_title
from apps.correspondence.templating import SAMPLE_VALUES, fill, problems
from apps.workpapers.evidence import contains_pan

PERMISSION = "correspondence.templates_manage"
TEXT_FIELDS = ("addressee", "subject", "body")
CLONEABLE = (TemplateStatus.ACTIVE, TemplateStatus.ARCHIVED)
SAMPLE_SIGNATORY = "اسم الموقّع"


def start_draft(template_id, source_version_id=None, *, actor, ip) -> TemplateVersion:
    """مسودة من النسخة المفعّلة، أو من `source_version_id`. ومن بدأها من معدّليها ولو لم يغيّر حرفاً."""
    _require(actor)
    with transaction.atomic():
        template = _locked_template(pk=template_id)
        if template.versions.filter(status=TemplateStatus.DRAFT).exists():
            raise ValidationError(_("لهذا القالب مسودة قائمة. أكملها أو أهملها أولاً."))
        # المهملة لم يعتمدها أحد، واستنساخها يُسقط من كتبها من المنع
        cloneable = template.versions.filter(status__in=CLONEABLE)
        wanted = {"pk": source_version_id} if source_version_id else {"status": TemplateStatus.ACTIVE}
        source = cloneable.filter(**wanted).first()
        if source is None:
            raise ValidationError(_("لا تُنشأ المسودة إلا من نسخة مفعّلة أو مؤرشفة من القالب نفسه."))
        version = TemplateVersion.objects.create(
            template=template,
            version_no=template.versions.aggregate(last=Max("version_no"))["last"] + 1,
            created_by=actor,
            **texts_of(source),
        )
        TemplateEditor.objects.create(version=version, user=actor)
        _record("letter_template_created", version, actor, ip, source_version_no=source.version_no)
    return version


def edit_draft(version_id, texts, *, seen_fingerprint, actor, ip) -> TemplateVersion:
    """يحفظ النصوص الثلاثة ويلغي المعاينة ويسجّل المعدّل، ولو أعاد النص كما كان."""
    _require(actor)
    with transaction.atomic():
        version = _locked_draft(version_id, seen_fingerprint)
        old = texts_of(version)
        for field in TEXT_FIELDS:
            setattr(version, field, clean_text(texts.get(field)).replace("\r\n", "\n"))  # أسطر المتصفح
        _check_texts(version)
        version.previewed_at = None
        version.save()
        TemplateEditor.objects.get_or_create(version=version, user=actor)
        changed = [field for field in TEXT_FIELDS if old[field] != getattr(version, field)]
        _record("letter_template_edited", version, actor, ip, fields=changed)
    return version


def preview(version_id, *, actor, ip) -> bytes:
    """PDF النسخة بقيم وهمية وعلامة «مسودة»، من النص المحفوظ تحت القفل، فما يُفعَّل هو ما عُرض."""
    _require(actor)
    with transaction.atomic():
        version = _locked_version(version_id)
        texts = {field: fill(text, SAMPLE_VALUES) for field, text in texts_of(version).items()}
        content = render_letter_pdf(
            LetterContent(**texts, signatory_name=SAMPLE_SIGNATORY, signatory_title=printed_title(Issuer.DIRECTOR)), draft=True
        )
        if version.status == TemplateStatus.DRAFT:
            version.previewed_at = timezone.now()
            version.save()
        _record("letter_template_previewed", version, actor, ip)
    return content


def activate(version_id, *, seen_fingerprint, actor, ip) -> TemplateVersion:
    """يفعّل المسودة ويؤرشف المفعّلة قبلها. الكتب القائمة تبقى على نسختها."""
    _require(actor)
    with transaction.atomic():
        version = _locked_draft(version_id, seen_fingerprint)
        if problem := activation_problem(version, actor):
            raise ValidationError(problem)
        _check_texts(version)
        previous = version.template.versions.get(status=TemplateStatus.ACTIVE)
        previous.status = TemplateStatus.ARCHIVED
        previous.save()
        version.status = TemplateStatus.ACTIVE
        version.activated_by, version.activated_at = actor, timezone.now()
        version.save()
        _record("letter_template_activated", version, actor, ip, archived_version_no=previous.version_no)
    return version


def discard(version_id, *, seen_fingerprint, actor, ip) -> TemplateVersion:
    _require(actor)
    with transaction.atomic():
        version = _locked_draft(version_id, seen_fingerprint)
        version.status = TemplateStatus.DISCARDED
        version.save()
        _record("letter_template_discarded", version, actor, ip)
    return version


def texts_of(version) -> dict[str, str]:
    return {field: getattr(version, field) for field in TEXT_FIELDS}


def content_fingerprint(version) -> str:
    return hashlib.sha256(json.dumps(texts_of(version), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def is_editor(version, user) -> bool:
    return version.editors.filter(user=user).exists()


def activation_problem(version, user) -> str | None:
    """لماذا لا يفعّل `user` هذه المسودة الآن."""
    if is_editor(version, user):
        managers = User.objects.filter(users_with_permission_q(PERMISSION), is_active=True, is_deleted=False)
        if not managers.exclude(pk=user.pk).exists():
            return _("من عدّل المسودة لا يفعّلها، ولا يوجد حساب فعّال غير حسابك يملك تفعيلها. يلزم حساب مدير آخر.")
        if not managers.exclude(pk__in=version.editors.values("user")).exists():
            return _("شارك في تعديل هذه المسودة كل من يستطيع تفعيلها، فلا يفعّلها أحد. أهملها وابدأ مسودة جديدة.")
        return _("شاركت في تعديل هذه المسودة، فيفعّلها غيرك.")
    if version.previewed_at is None:
        return _("عاين المسودة قبل تفعيلها. كل حفظ يلغي المعاينة السابقة.")
    return None


def allowed_actions(user, version) -> dict[str, bool]:
    """ما تقبله الخدمات من هذا المستخدم على هذه النسخة الآن."""
    may = user.has_permission(PERMISSION)
    is_draft = may and version.status == TemplateStatus.DRAFT
    return {
        "clone": may
        and version.status in CLONEABLE
        and not version.template.versions.filter(status=TemplateStatus.DRAFT).exists(),
        "edit": is_draft,
        "activate": is_draft and activation_problem(version, user) is None,
        "discard": is_draft,
    }


def _require(user):
    if not user.has_permission(PERMISSION):
        raise PermissionDenied


def _locked_template(**lookup):
    return get_object_or_404(LetterTemplate.objects.select_for_update(of=("self",)), **lookup)


def _locked_version(version_id):
    """قالب النسخة مقفلاً، ثم النسخة كما هي الآن."""
    template_id = TemplateVersion.objects.filter(pk=version_id).values_list("template_id", flat=True).first()
    if template_id is None:
        raise Http404
    template = _locked_template(pk=template_id)
    return template.versions.select_related("template").get(pk=version_id)


def _locked_draft(version_id, seen_fingerprint):
    version = _locked_version(version_id)
    if version.status != TemplateStatus.DRAFT:
        raise ValidationError(not_draft_message())
    if seen_fingerprint != content_fingerprint(version):
        raise ValidationError(_("تغيّرت النسخة بعد فتح الصفحة؛ أعد فتحها واقرأها قبل المتابعة."), code=STALE)
    return version


def not_draft_message():
    return _("هذه النسخة لم تعد مسودة، فلا تتغير.")


def _check_texts(version):
    errors = {
        field: _("النص يحتوي رقم بطاقة كاملاً؛ احذفه أو قنّعه.") for field, text in texts_of(version).items() if contains_pan(text)
    }
    errors = empty_text_errors(version) | errors
    others = {field.name for field in version._meta.fields}.difference(TEXT_FIELDS)
    try:
        version.clean_fields(exclude=others.union(errors))
    except ValidationError as error:
        errors.update(error.message_dict)
    if errors:
        raise ValidationError(errors)
    if found := problems(version.template.key, texts_of(version)):
        raise ValidationError(found)


def _record(event_code, version, actor, ip, **detail):
    auditlog.record(
        event_code,
        actor=actor,
        ip=ip,
        object_type="TemplateVersion",
        object_id=version.pk,
        template=version.template.key,
        version_no=version.version_no,
        **detail,
    )
