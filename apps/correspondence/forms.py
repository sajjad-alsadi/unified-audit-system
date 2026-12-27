"""نماذج شاشات سجل البريد. القواعد كلها في الخدمات؛ وهنا الأنواع والاختيارات وما يُعرض للمستخدم."""
import re

from django import forms
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.core.parsing import normalize_digits
from apps.core.widgets import UasDateInput
from apps.correspondence import incoming, outgoing
from apps.correspondence.access import linkable_engagements, visible_entries
from apps.correspondence.commissions import holds_reference
from apps.correspondence.common import MAX_REASON_LENGTH, entry_label
from apps.correspondence.entries import level_sources, may_reclassify, strictest
from apps.correspondence.files import PDF_EXTENSIONS, SCAN_EXTENSIONS, active_files, uploads_open
from apps.correspondence.models import (
    MAX_BODY_LENGTH,
    MAX_INSTRUCTIONS_LENGTH,
    Circulation,
    Classification,
    Direction,
    Entry,
    Issuer,
    Kind,
    PartyType,
    ReceivedVia,
)
from apps.correspondence.numbering import opening_state, today
from apps.correspondence.referrals import assignable
from apps.correspondence.register_pdf import BOTH
from apps.universe.models import AuditableEntity
from apps.workpapers.evidence import MAX_FILE_SIZE_BYTES

MAX_OPENING_NUMBER = 999_999
MAX_TEXT_LENGTH = 4000
MAX_TOTAL_BYTES = MAX_FILE_SIZE_BYTES  # لكل ملفات الطلب؛ والخادم الأمامي يرفض فوق 60 ميجابايت (deploy/nginx.conf)
PAN_LABEL = _("أقرّ بأن الملفات خالية من أرقام البطاقات الكاملة")
FILE_HINT = _("PDF أو صورة أو مستند، حتى 50 ميجابايت للملف. احفظ البريد الإلكتروني PDF قبل رفعه.")
FILES_HINT = _("PDF أو صور أو مستندات، مجموعها حتى 50 ميجابايت؛ أضف ما زاد من صفحة القيد. احفظ البريد الإلكتروني PDF قبل رفعه.")
EMPTY_CHOICE = ("", "---------")


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data] if data else []
        return [super(MultipleFileField, self).clean(item, initial) for item in files]


def text_length(field):
    return Entry._meta.get_field(field).max_length


def one_line(text):
    """سطر واحد في السجل والتنبيهات، وإن كُتب في مربع من سطرين."""
    return re.sub(r"\s*[\r\n]+\s*", " ", text)


def accept(extensions):
    """ما يعرضه المتصفح للاختيار؛ والخادم هو الحَكَم."""
    return {"accept": ",".join(sorted(extensions))}


def shown_for(field, value):
    """يُظهر app.js الحقل حين يحمل `field` هذه القيمة وحدها، ويُبقي نصه وخطأه؛ والخادم هو الحَكَم."""
    return {"data-shown-for": f"{field}={value}"}


class SectionedForm(forms.Form):
    """نموذج بمجموعات معنونة: `SECTIONS` = (العنوان، أسماء الحقول) بترتيب العرض."""

    SECTIONS = ()

    @property
    def sections(self):
        """المجموعات بحقولها الموجودة في هذا النموذج؛ ما خلا من الحقول لا يُعرض."""
        for title, names in self.SECTIONS:
            if fields := [self[name] for name in names if name in self.fields]:
                yield {"title": title, "fields": fields}


class IncomingForm(SectionedForm):
    """تسجيل الوارد، وتعديله حين يُمرَّر `entry`: بلا ملفات ولا تصنيف ولا مهمة، فلكل منها إجراؤه."""

    SECTIONS = (
        (_("الجهة المرسلة"), ("party_type", "party_entity", "party_name", "party_unit")),
        (_("الكتاب"), ("subject", "their_number", "their_date", "notes")),
        (_("الاستلام والربط"), ("received_on", "received_via", "engagement", "classification", "circulation_scope")),
        (_("الملفات"), ("files", "pan_attestation", "no_file_reason")),
    )

    party_type = forms.ChoiceField(label=_("نوع الجهة"), choices=[EMPTY_CHOICE, *PartyType.choices])
    party_entity = forms.ModelChoiceField(
        label=_("الجهة الداخلية"),
        queryset=AuditableEntity.objects.none(),
        required=False,
        widget=forms.Select(attrs=shown_for("party_type", PartyType.INTERNAL)),
        help_text=_("للنوع «داخلي» فقط."),
    )
    party_name = forms.CharField(
        label=_("اسم الجهة الخارجية"),
        required=False,
        max_length=text_length("party_name"),
        widget=forms.TextInput(attrs=shown_for("party_type", PartyType.EXTERNAL)),
        help_text=_("للنوع «خارجي» فقط. اسم العتبة والبنك المركزي يُملأ تلقائياً."),
    )
    party_unit = forms.CharField(label=_("الدائرة أو القسم لديهم (اختياري)"), required=False, max_length=text_length("party_unit"))
    their_number = forms.CharField(label=_("رقم كتابهم (اختياري)"), required=False, max_length=text_length("their_number"))
    their_date = forms.DateField(label=_("تاريخ كتابهم (اختياري)"), required=False, widget=UasDateInput())
    received_on = forms.DateField(label=_("تاريخ الاستلام"), widget=UasDateInput())
    received_via = forms.ChoiceField(label=_("طريقة الوصول"), choices=[EMPTY_CHOICE, *ReceivedVia.choices])
    subject = forms.CharField(
        label=_("الموضوع"), max_length=text_length("subject"), widget=forms.Textarea(attrs={"rows": 2})
    )
    notes = forms.CharField(
        label=_("ملاحظات (اختياري)"), required=False, max_length=MAX_TEXT_LENGTH, widget=forms.Textarea(attrs={"rows": 3})
    )
    engagement = forms.ModelChoiceField(
        label=_("المهمة (اختياري)"),
        queryset=None,
        required=False,
        widget=forms.Select(attrs={"data-wide": True}),
        help_text=_("ربط الوارد بمهمة يجعله مرئياً لفريقها، ما لم يكن «سري للغاية»."),
    )
    classification = forms.ChoiceField(label=_("التصنيف"), choices=Classification.choices)
    circulation_scope = forms.ChoiceField(label=_("نطاق التداول"), choices=Circulation.choices)
    files = MultipleFileField(label=_("الملفات"), required=False, help_text=FILES_HINT)
    pan_attestation = forms.BooleanField(label=PAN_LABEL, required=False, help_text=_("إلزامي عند إرفاق ملف."))
    no_file_reason = forms.CharField(
        label=_("سبب غياب الملف ومكان الأصل"),
        required=False,
        max_length=MAX_REASON_LENGTH,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=_("يُكتب حين لا يُرفق ملف، ومنه ملف رفضه النظام."),
    )
    confirm_duplicate = forms.BooleanField(label=_("ليس مكرراً؛ سجّله"), required=False)
    confirmed_letter = forms.CharField(required=False, widget=forms.HiddenInput)
    total_size_error = _("مجموع الملفات يتجاوز 50 ميجابايت. اختر أقل منها، ثم أضف البقية من صفحة القيد.")

    def __init__(self, *args, user, entry=None, **kwargs):
        initial = {
            "received_on": today(),
            "received_via": ReceivedVia.PAPER,
            "classification": Classification.SECRET,
            "circulation_scope": Circulation.LIMITED,
        }
        if entry is not None:
            initial = {field: getattr(entry, field) for field in incoming.EDITABLE_FIELDS}
        super().__init__(*args, initial=initial, **kwargs)
        entities = AuditableEntity.objects.filter(is_active=True, is_deleted=False)
        if entry is not None and entry.party_entity_id:
            entities = entities | AuditableEntity.objects.filter(pk=entry.party_entity_id)
        self.fields["party_entity"].queryset = entities.order_by("name_ar")
        removed = set()
        if entry is None:
            self.fields["engagement"].queryset = linkable_engagements(user).order_by("-engagement_year", "-sequence")
            if not uploads_open():
                removed = {"files", "pan_attestation"}
        else:
            removed = {"engagement", "classification", "circulation_scope", "files", "pan_attestation", "confirm_duplicate", "confirmed_letter"}
            if active_files(entry).exists():
                removed.add("no_file_reason")
        for name in removed:
            del self.fields[name]

    @property
    def max_total_bytes(self):
        return MAX_TOTAL_BYTES

    @property
    def duplicate_confirmation(self):
        return [self["confirm_duplicate"], self["confirmed_letter"]]

    def clean_subject(self):
        return one_line(self.cleaned_data["subject"])

    def clean_files(self):
        uploads = self.cleaned_data["files"]
        if sum(upload.size for upload in uploads) > MAX_TOTAL_BYTES:
            raise forms.ValidationError(self.total_size_error)
        return uploads

    def is_confirmed(self):
        """أكّد المستخدم أن هذا الكتاب نفسه ليس مكرراً؛ وتغيير جهته أو رقمه أو تاريخه يعيد التحذير."""
        data = self.cleaned_data
        return data["confirm_duplicate"] and data["confirmed_letter"] == incoming.letter_key(data)

    def ask_to_confirm(self):
        self.data = self.data.copy()
        self.data.pop("confirm_duplicate", None)
        self.data["confirmed_letter"] = incoming.letter_key(self.cleaned_data)


class SignatoryField(forms.ModelChoiceField):
    def label_from_instance(self, user):
        return user.full_name or user.username


class ReceivedField(forms.ModelChoiceField):
    """وارد من نطاق المستخدم، برقمه وموضوعه."""

    def __init__(self, **kwargs):
        # رفض واحد لما هو محجوب أو مغلق أو غير موجود
        messages = {"invalid_choice": _("الوارد غير موجود أو مغلق أو خارج نطاقك.")}
        super().__init__(queryset=None, required=False, error_messages=messages, **kwargs)

    def label_from_instance(self, entry):
        return entry_label(entry)

    def to_python(self, value):
        try:
            return super().to_python(value)
        except forms.ValidationError:  # ومنه ما ليس معرّفاً أصلاً
            raise forms.ValidationError(self.error_messages["invalid_choice"], code="invalid_choice")


CLOSES_LABEL = _("رد نهائي يُغلق الوارد حين تُرفع نسخته الموقّعة")
CLOSES_HINT = _("أزل العلامة إن كان رداً جزئياً، فيبقى الوارد مفتوحاً.")


class ReadyForm(SectionedForm):
    """كتاب صادر جاهز، وتعديله حين يُمرَّر `entry`: بلا تصنيف ولا مهمة ولا وارد، فلكل منها إجراؤه."""

    SECTIONS = (
        (_("الكتاب"), ("addressee", "subject")),
        (_("المُصدِر والموقّع"), ("issuer", "signatory")),
        (_("الرد على وارد"), ("reply_to", "closes_transaction")),
        (_("الربط والتصنيف"), ("engagement", "classification", "circulation_scope")),
        (_("ملف الكتاب"), ("file", "pan_attestation")),
    )

    addressee = forms.CharField(
        label=_("الجهة المرسل إليها"),
        max_length=text_length("addressee"),
        widget=forms.TextInput(attrs={"data-wide": True}),
        help_text=_("كما تُكتب في الكتاب، مثل «فروع الشركة»."),
    )
    subject = forms.CharField(
        label=_("الموضوع"), max_length=text_length("subject"), widget=forms.Textarea(attrs={"rows": 2})
    )
    issuer = forms.TypedChoiceField(label=_("المُصدِر"), choices=Issuer.choices, coerce=int, initial=Issuer.DIRECTOR)
    signatory = SignatoryField(
        label=_("الموقّع"),
        queryset=None,
        required=False,
        help_text=_("اتركه ليُؤخذ من المُصدِر، واختره إن كان له أكثر من موقّع."),
    )
    reply_to = ReceivedField(
        label=_("الوارد الذي يرد عليه (اختياري)"),
        widget=forms.Select(attrs={"data-wide": True}),
        help_text=_("الرد على وارد «سري للغاية» يُحفظ بتصنيفه."),
    )
    closes_transaction = forms.BooleanField(label=CLOSES_LABEL, required=False, initial=True, help_text=CLOSES_HINT)
    engagement = forms.ModelChoiceField(
        label=_("المهمة (اختياري)"),
        queryset=None,
        required=False,
        widget=forms.Select(attrs={"data-wide": True}),
        help_text=_("ربط الكتاب بمهمة يجعله مرئياً لفريقها، ما لم يكن «سري للغاية»."),
    )
    classification = forms.ChoiceField(label=_("التصنيف"), choices=Classification.choices, initial=Classification.SECRET)
    circulation_scope = forms.ChoiceField(label=_("نطاق التداول"), choices=Circulation.choices, initial=Circulation.LIMITED)
    file = forms.FileField(
        label=_("ملف الكتاب النهائي"),
        widget=forms.FileInput(attrs=accept(PDF_EXTENSIONS)),
        help_text=_("PDF حتى 50 ميجابايت، كما سيُطبع ويُوقَّع. المرفقات تُضاف من صفحة الكتاب."),
    )
    pan_attestation = forms.BooleanField(label=PAN_LABEL)
    seen_fingerprint = forms.CharField(required=False, widget=forms.HiddenInput)
    # أرقام الملفات التي كانت في الكتاب حين فُتحت الصفحة، لتمييز ما أُضيف أو سُحب بعدها
    seen_files = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, user, entry=None, reply_to=None, fingerprint="", file_ids=(), **kwargs):
        initial = {}
        if reply_to is not None:  # من زر «رد» في صفحة الوارد
            initial = {"reply_to": reply_to.pk, "addressee": reply_to.party_name}
            if linkable_engagements(user).filter(pk=reply_to.engagement_id).exists():
                initial["engagement"] = reply_to.engagement_id
            if reply_to.classification == Classification.TOP_SECRET:
                initial["classification"] = Classification.TOP_SECRET
        candidates = {issuer: list(outgoing.signatories(issuer)) for issuer in self.offered_issuers(entry)}
        if entry is not None:
            initial = {
                "addressee": entry.addressee,
                "subject": entry.subject,
                "issuer": entry.issuer,
                "seen_fingerprint": fingerprint,
                "seen_files": ",".join(file_ids),
            }
            # الموقّع الوحيد يُؤخذ من المُصدِر، فلا يبقى مختاراً حين يتغير المُصدِر
            if entry.signatory in candidates[entry.issuer] and len(candidates[entry.issuer]) > 1:
                initial["signatory"] = entry.signatory_id
        super().__init__(*args, initial=initial, **kwargs)
        signatory = self.fields["signatory"]
        signatory.queryset = User.objects.filter(pk__in=[account.pk for found in candidates.values() for account in found])
        signatory.choices = [("", _("موقّع المُصدِر"))] + [
            (issuer.label, [(account.pk, signatory.label_from_instance(account)) for account in found])
            for issuer, found in candidates.items()
            if found
        ]
        removed = set() if uploads_open() else {"file", "pan_attestation"}
        if entry is None:
            self.fields["engagement"].queryset = linkable_engagements(user).order_by("-engagement_year", "-sequence")
            self.fields["reply_to"].queryset = outgoing.replyable(user).order_by("-dated_on", "-number")
            removed |= {"seen_fingerprint", "seen_files"}
        else:
            removed |= {"reply_to", "closes_transaction", "engagement", "classification", "circulation_scope"}
            if "file" in self.fields:
                self.fields["file"].required = self.fields["pan_attestation"].required = False
                self.fields["file"].label = _("ملف بديل (اختياري)")
                self.fields["file"].help_text = _("PDF حتى 50 ميجابايت، يحل محل الملف الحالي. اتركه فارغاً ليبقى الحالي.")
                self.fields["pan_attestation"].help_text = _("إلزامي عند إرفاق ملف.")
        for name in removed & self.fields.keys():
            del self.fields[name]

    def offered_issuers(self, entry):
        """المُصدِرون الذين يُعرض موقّعوهم."""
        return list(Issuer)

    @property
    def max_total_bytes(self):
        return MAX_TOTAL_BYTES

    @property
    def total_size_error(self):
        """تُملأ عند العرض لا عند التحميل، وإلا ثبتت بالعربية في كل اللغات."""
        return _("حجم الملف يتجاوز الحد الأقصى (%(mb)s ميجابايت). اختر ملفاً أصغر أو قسّمه إلى أجزاء.") % {"mb": 50}

    def clean_addressee(self):
        return one_line(self.cleaned_data["addressee"])

    def clean_subject(self):
        return one_line(self.cleaned_data["subject"])

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if upload and upload.size > MAX_TOTAL_BYTES:
            raise forms.ValidationError(self.total_size_error)
        return upload

    def clean(self):
        data = super().clean()
        if data.get("file") and "pan_attestation" not in self.errors and not data.get("pan_attestation"):
            self.add_error("pan_attestation", _("أقرّ بخلو الملف من أرقام البطاقات قبل رفعه."))
        return data

    def show_as_current(self, fingerprint, file_ids):
        """بعد عرض المحتوى الحالي بجانب ما كُتب: الحفظ التالي مقصود، فيحمل بصمة ما عُرض وملفاته."""
        self.data = self.data.copy()
        self.data["seen_fingerprint"] = fingerprint
        self.data["seen_files"] = ",".join(file_ids)


class ArabicTextField(forms.CharField):
    """نص الكتاب عربي مهما كانت لغة الواجهة. ويُعدّ السطر الجديد حرفاً كما يعدّه المتصفح، وإن أرسله حرفين."""

    def __init__(self, *, rows, **kwargs):
        super().__init__(widget=forms.Textarea(attrs={"rows": rows, "dir": "rtl", "lang": "ar"}), **kwargs)

    def to_python(self, value):
        return super().to_python(value).replace("\r\n", "\n")


class LetterTextForm(SectionedForm):
    """حقول نص الكتاب، في الكتاب المحرَّر وفي قالبه."""

    addressee = ArabicTextField(label=_("إلى"), max_length=text_length("addressee"), rows=2)
    subject = ArabicTextField(label=_("الموضوع"), max_length=text_length("subject"), rows=2)
    body = ArabicTextField(
        label=_("النص"),
        max_length=MAX_BODY_LENGTH,
        rows=12,
        help_text=_("كل سطر فقرة. «إلى/» و«م/» والتحية والخاتمة والتوقيع تطبعها الورقة، فلا تكتبها هنا."),
    )

    def clean_addressee(self):
        return one_line(self.cleaned_data["addressee"])

    def clean_subject(self):
        return one_line(self.cleaned_data["subject"])


class LetterForm(LetterTextForm, ReadyForm):
    """كتاب محرَّر، وتعديله حين يُمرَّر `entry`: نصه بدل الملف. وكتاب المهمة مُصدِره ثابت فلا يُعرض.

    والمرجع اليدوي لكتاب الانتهاء ما دام بلا كتاب بدء يراه المستخدم مرقّماً في السجل.
    """

    SECTIONS = (
        (_("نص الكتاب"), ("addressee", "subject", "body")),
        (_("كتاب بدء خارج النظام"), outgoing.MANUAL_FIELDS),
        *ReadyForm.SECTIONS[1:4],
    )

    file = None
    pan_attestation = None
    manual_reference = forms.CharField(
        label=_("عدد كتاب البدء"),
        required=False,
        max_length=Entry._meta.get_field("manual_reference").max_length,
        widget=forms.TextInput(attrs={"dir": "ltr"}),
        help_text=_("لكتاب بدء لم يُسجَّل في سجل البريد. اكتب عدده وتاريخه معاً، ويظهران في صفحة القيد بوسم «مرجع يدوي»."),
    )
    manual_reference_on = forms.DateField(label=_("تاريخ كتاب البدء"), required=False, widget=UasDateInput())

    def __init__(self, *args, user, entry=None, **kwargs):
        super().__init__(*args, user=user, entry=entry, **kwargs)
        self.withdrawn = {}
        numbered = Q(engagement=entry and entry.engagement_id, kind=Kind.START, status__in=outgoing.SIGNABLE_STATUSES)
        if entry and entry.kind == Kind.END and not entry.refers_to_id and not visible_entries(user).filter(numbered).exists():
            self.initial |= {name: getattr(entry, name) for name in outgoing.MANUAL_FIELDS}
        else:
            self.withdrawn = {name: self.fields.pop(name) for name in outgoing.MANUAL_FIELDS}
        self.entry, self.user = entry, user
        if entry is None:
            return
        self.initial["body"] = entry.body
        if entry.is_about_engagement:
            del self.fields["issuer"]

    def clean(self):
        """ما كُتب في حقلي المرجع اليدوي ثم زالا من النموذج والصفحة مفتوحة لا يسقط صامتاً: يُرفض الحفظ بسببه ويُذكر ما كُتب."""
        data = super().clean()
        if self.entry is None or self.entry.kind != Kind.END or self.entry.status not in outgoing.EDITABLE_STATUSES:
            return data  # والمرقّم ترفضه الخدمة بسببه
        sent = {name: self.data[name] for name in self.withdrawn if name in self.data}
        if any(self.withdrawn[name].has_changed(getattr(self.entry, name), value) for name, value in sent.items()):
            problems = [outgoing.manual_reference_problem(self.entry, self.user)]
            if typed := " · ".join(f"\u2068{value}\u2069" for value in sent.values() if value.strip()):
                kept = _("لم يُحفظ شيء. ما كتبته باقٍ في النموذج أدناه، عدا المرجع اليدوي: %(values)s.")
                problems.append(kept % {"values": typed})
            self.add_error(None, [problem for problem in problems if problem])
        return data

    def offered_issuers(self, entry):
        return [Issuer(entry.issuer)] if entry and entry.is_about_engagement else super().offered_issuers(entry)


class TemplateForm(LetterTextForm):
    """نص نسخة قالب. الحقول والأقواس تفحصها الخدمة."""

    SECTIONS = ((_("نص القالب"), ("addressee", "subject", "body")),)

    seen_fingerprint = forms.CharField(required=False, widget=forms.HiddenInput)

    def show_as_current(self, fingerprint):
        """كما في `ReadyForm`: الحفظ التالي مقصود، فيحمل بصمة ما عُرض."""
        self.data = self.data.copy()
        self.data["seen_fingerprint"] = fingerprint


class OpeningNumberField(forms.IntegerField):
    widget = forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"})

    def to_python(self, value):
        return super().to_python(normalize_digits(value) if isinstance(value, str) else value)


class OpeningForm(SectionedForm):
    """آخر رقم مستعمل في السجل الورقي لكل اتجاه؛ والاتجاه المقفل يُعرض ولا يُرسل."""

    SECTIONS = ((_("السجل الورقي"), ("incoming", "outgoing")),)

    incoming = OpeningNumberField(
        label=_("آخر رقم مستعمل في سجل الوارد"), required=False, min_value=0, max_value=MAX_OPENING_NUMBER
    )
    outgoing = OpeningNumberField(
        label=_("آخر رقم مستعمل في سجل الصادر"), required=False, min_value=0, max_value=MAX_OPENING_NUMBER
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for direction in Direction.values:
            field = self.fields[direction]
            field.initial, problem = opening_state(direction)
            if problem:
                field.disabled, field.help_text = True, problem

    @property
    def is_open(self):
        return any(not field.disabled for field in self.fields.values())

    def clean(self):
        data = super().clean()
        if not self.errors and all(value is None for value in data.values()):
            raise forms.ValidationError(_("أدخل رقماً واحداً على الأقل؛ الصفر يعني أن السجل يبدأ من 1."))
        return data

    def changes(self):
        """الاتجاهات المفتوحة التي تغيّرت قيمتها فعلاً."""
        return {
            direction: value
            for direction, value in self.cleaned_data.items()
            if value is not None and not self.fields[direction].disabled and value != self.fields[direction].initial
        }


class RegisterForm(forms.Form):
    """كشف السجل: من أول السنة إلى اليوم ما لم يُغيَّر."""

    direction = forms.ChoiceField(label=_("الاتجاه"), choices=[(BOTH, _("الصادر والوارد")), *Direction.choices])
    date_from = forms.DateField(label=_("من تاريخ"), widget=UasDateInput(), initial=lambda: today().replace(month=1, day=1))
    date_to = forms.DateField(label=_("إلى تاريخ"), widget=UasDateInput(), initial=today)

    def clean(self):
        data = super().clean()
        if not self.errors and data["date_to"] < data["date_from"]:
            self.add_error("date_to", _("نهاية الفترة قبل بدايتها."))
        return data


class SubmitForm(forms.Form):
    """يُعرض حين يلزم مراجع وحده."""

    reviewer = SignatoryField(label=_("المراجع"), queryset=None, help_text=_("شارك مدير القسم في إعداد هذا الكتاب، فيراجعه غيره قبل اعتماده."))

    def __init__(self, *args, entry, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reviewer"].queryset = outgoing.eligible_reviewers(entry)


class ReasonForm(forms.Form):
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, label, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reason"].label = label


class CloseForm(forms.Form):
    KEEP = "keep"

    preset = forms.ChoiceField(
        label=_("سبب الإغلاق"), required=False, initial=KEEP, choices=[(KEEP, _("للحفظ والعلم")), ("", _("سبب آخر"))]
    )
    reason = forms.CharField(
        label=_("تفاصيل السبب"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=_("إلزامية مع «سبب آخر»."),
    )

    def full_reason(self):
        text = self.data.get("reason", "").strip()
        if self.data.get("preset") != self.KEEP:
            return text
        return f"{incoming.KEEPING_REASON}: {text}" if text else incoming.KEEPING_REASON


class ReferForm(forms.Form):
    """إحالة وارد؛ وتبدأ إعادتها بما في الإحالة القائمة، ليُغيَّر منها ما يلزم وحده."""

    assignee = SignatoryField(
        label=_("أُحيل إلى"), queryset=User.objects.none(), error_messages={"invalid_choice": _("اختر من القائمة موظفاً تحيل إليه.")}
    )
    due_on = forms.DateField(label=_("المهلة (اختياري)"), required=False, widget=UasDateInput())
    instructions = forms.CharField(
        label=_("التوجيه (اختياري)"),
        required=False,
        max_length=MAX_INSTRUCTIONS_LENGTH,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("يراه كل من يرى القيد."),
    )
    seen_referral_id = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, user, entry, **kwargs):
        current = entry.current_referral
        initial = {"seen_referral_id": entry.current_referral_id}
        if current:
            due_on = current.due_on if current.due_on and current.due_on >= today() else None
            initial |= {"assignee": current.assignee_id, "due_on": due_on, "instructions": current.instructions}
        super().__init__(*args, initial=initial, **kwargs)
        self.fields["assignee"].queryset = assignable(user)

    def show_as_current(self, referral_id):
        """بعد عرض الإحالة الأحدث يصلح الإرسال التالي عليها."""
        self.data = self.data.copy()
        self.data["seen_referral_id"] = str(referral_id or "")


class ReopenForm(forms.Form):
    reason = forms.CharField(label=_("سبب إعادة الفتح"), widget=forms.Textarea(attrs={"rows": 2}))


class ReclassifyForm(forms.Form):
    classification = forms.ChoiceField(label=_("التصنيف"))
    circulation_scope = forms.ChoiceField(label=_("نطاق التداول"))

    def __init__(self, *args, entry, can_lower, **kwargs):
        super().__init__(
            *args, initial={"classification": entry.classification, "circulation_scope": entry.circulation_scope}, **kwargs
        )
        # الكتاب لا ينزل عن كتاب البدء الذي يشير إليه ولا عن قيد تقريره، ولا الرد عن وارد «سري للغاية»
        floors = Entry.objects.filter(level_sources(entry)) if can_lower else [entry]
        level = strictest(floors) if floors else (None, None)
        for (name, enum), lowest in zip((("classification", Classification), ("circulation_scope", Circulation)), level, strict=True):
            allowed = incoming.raisable(enum.values, lowest) if lowest else enum.values
            if name == "classification" and entry.reply_to and entry.reply_to.classification == Classification.TOP_SECRET:
                allowed = [Classification.TOP_SECRET]
            self.fields[name].choices = [choice for choice in enum.choices if choice[0] in allowed]
        if entry.classification != Classification.TOP_SECRET and holds_reference(entry):
            self.fields["classification"].help_text = _(
                "رفع هذا الوارد إلى «سري للغاية» يزيل مرجع التكليف من المهمة ومسودات كتبها، ولا يعود بخفضه. ويعود ما قُدّم منها للاعتماد إلى مسودة."
            )

    @property
    def has_choice(self):
        return any(len(field.choices) > 1 for field in self.fields.values())


class LinkForm(forms.Form):
    engagement = forms.ModelChoiceField(label=_("المهمة"), queryset=None, required=False, empty_label=_("بلا مهمة"))

    def __init__(self, *args, user, entry, **kwargs):
        super().__init__(*args, initial={"engagement": entry.engagement_id}, **kwargs)
        self.fields["engagement"].queryset = linkable_engagements(user).order_by("-engagement_year", "-sequence")
        if entry.engagement_id is None:
            self.fields["engagement"].required = True
            self.fields["engagement"].empty_label = "---------"
        elif holds_reference(entry):
            self.fields["engagement"].help_text = _(
                "نقل هذا الوارد أو فكه يزيل مرجع التكليف من المهمة ومسودات كتبها، ولا يعود بإعادة الربط. ويعود ما قُدّم منها للاعتماد إلى مسودة."
            )


class ReplyForm(forms.Form):
    """تغيير ما يرد عليه الكتاب. ومن حُجب عنه وارده الحالي يرى النموذج كأن الكتاب بلا وارد."""

    reply_to = ReceivedField(
        label=_("الوارد الذي يرد عليه"), empty_label=_("ليس رداً على وارد"), widget=forms.Select(attrs={"data-wide": True})
    )
    closes_transaction = forms.BooleanField(label=CLOSES_LABEL, required=False, help_text=CLOSES_HINT)
    seen_reply = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, user, entry, current, **kwargs):
        initial = {
            "reply_to": current and current.pk,
            "closes_transaction": entry.closes_transaction if current else True,
            "seen_reply": outgoing.reply_token(entry),
        }
        super().__init__(*args, initial=initial, **kwargs)
        field = self.fields["reply_to"]
        field.queryset = outgoing.replyable(user, current and current.pk).order_by("-dated_on", "-number")
        if entry.classification != Classification.TOP_SECRET and not may_reclassify(user, entry):
            field.queryset = field.queryset.exclude(classification=Classification.TOP_SECRET)  # يرفع الكتاب، فترفضه الخدمة
        if current is None:
            field.required = True
            field.empty_label = "---------"


class UploadForm(forms.Form):
    file = forms.FileField(label=_("الملف"), help_text=FILE_HINT)
    pan_attestation = forms.BooleanField(label=PAN_LABEL)


class ReportVersionField(forms.ModelChoiceField):
    def label_from_instance(self, version):
        return _("النسخة %(number)s") % {"number": version.version_no}


class SignedForm(forms.Form):
    """النسخة الموقّعة بإقراريها؛ ولقيد التقرير نسخته التي وُقّعت."""

    file = forms.FileField(
        label=_("النسخة الموقّعة"),
        widget=forms.FileInput(attrs=accept(SCAN_EXTENSIONS)),
        help_text=_("PDF أو صورة للكتاب بعد توقيعه، حتى 50 ميجابايت."),
    )
    report_version = ReportVersionField(label=_("نسخة التقرير التي وُقّعت"), queryset=None)
    match_attested = forms.BooleanField(label=_("أقرّ بأن النسخة مطابقة للأصل المعتمد وتحمل رقمه الصحيح"))
    pan_attestation = forms.BooleanField(label=PAN_LABEL)

    def __init__(self, *args, entry, **kwargs):
        super().__init__(*args, **kwargs)
        if entry.kind == Kind.REPORT:
            versions = outgoing.official_versions(entry).order_by("-version_no")
            latest = versions.first()
            self.fields["report_version"].queryset = versions
            self.fields["report_version"].initial = latest and latest.pk
        else:
            del self.fields["report_version"]


class WithdrawForm(forms.Form):
    reason = forms.CharField(label=_("سبب السحب"), widget=forms.Textarea(attrs={"rows": 2}))
    no_file_reason = forms.CharField(
        label=_("سبب غياب الملف ومكان الأصل"),
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=_("هذا آخر ملف في القيد."),
    )

    def __init__(self, *args, is_last, **kwargs):
        super().__init__(*args, **kwargs)
        if not is_last:
            del self.fields["no_file_reason"]
