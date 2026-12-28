"""نواقص الكتب: ما يلزم من كتب المهام ولم يُعتمد، وإغلاق بنودها (docs/specs/correspondence.md §6.4).

شرط واحد للبند ولزر الإنشاء ولقبول الخادم: `letter_needed` بند بلا كتاب قائم. ووجود الكتاب يُحسب من الواقع،
وما لا يرى المستخدم كتابه القائم يغيب عنه كله، بلا عدد ولا رسالة تدل عليه.
"""
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from apps.accounts.eligibility import register_scope
from apps.auditlog import service as auditlog
from apps.correspondence.access import visible_entries
from apps.correspondence.common import clean_reason
from apps.correspondence.models import (
    SIGNABLE_STATUSES,
    UNNUMBERED_STATUSES,
    Entry,
    GapDismissal,
    GapKind,
    Kind,
    Purpose,
    Status,
)
from apps.engagements.models import Engagement, EngagementStatus
from apps.reports.models import PeriodicReport

START, END, CANCELLATION = GapKind.START.value, GapKind.END.value, GapKind.CANCELLATION.value


@dataclass(frozen=True)
class MissingLetter:
    engagement: Engagement
    kind: str
    draft: Entry | None  # كتابها القائم ما دام غير معتمد

    @property
    def label(self):
        return GapKind(self.kind).label


def has_gap_list(user) -> bool:
    """للمدير ومعاونه، ولمسؤول الشعبة عن شعبته؛ ولا قائمة للمدقق."""
    return register_scope(user) in ("all", "division")


def missing_letters(user) -> list[MissingLetter]:
    """النواقص كما يراها المستخدم. عدد الاستعلامات ثابت مهما كثرت المهام."""
    return _missing(user, _listed(user), GapKind.values)


def needed_letter(user, engagements, kind) -> MissingLetter | None:
    """بند هذا الكتاب في مهمة واحدة كما في القائمة، أو None."""
    return next(iter(_missing(user, engagements, [kind])), None)


def _missing(user, engagements, kinds) -> list[MissingLetter]:
    rows = [(kind, engagement) for kind in kinds for engagement in _open_gaps(user, engagements, kind)]
    letter_ids = {engagement.letter_id for _kind, engagement in rows} - {None}
    drafts = visible_entries(user).filter(pk__in=letter_ids, status__in=UNNUMBERED_STATUSES).in_bulk()
    return [
        MissingLetter(engagement, kind, drafts.get(engagement.letter_id))
        for kind, engagement in rows
        if engagement.letter_id is None or engagement.letter_id in drafts
    ]


def letter_needed(user, engagement, kind) -> bool:
    """هل يلزم المهمةَ إنشاء هذا الكتاب الآن؟ شرط الإنشاء والزر معاً؛ ويُعاد فحصه بعد قفل المهمة.

    كتاب الإلغاء يحمل عدد كتاب البدء ومخاطَبه، فلا يلزم من لا يرى كتاب البدء نفسه. وكتاب الانتهاء كذلك مع مصدريه.
    """
    return _open_gaps(user, Engagement.objects.filter(pk=engagement.pk), kind).filter(letter_id=None).exists()


def first_results_report(engagement) -> PeriodicReport | None:
    """التقرير الذي عنه كتاب الانتهاء: أول تقرير نتائج صدر للمهمة. لا يتغير بعد إصداره، فما يصدر بعده متأخر عنه."""
    return PeriodicReport.objects.issued_results().filter(engagement=engagement).by_issue().first()


def sees_end_sources(user, engagement) -> bool:
    """هل يرى المستخدم تقرير المهمة، وقيده وكتاب بدئها المرقّم إن وُجدا؟ من حُجب عنه أحدهما لا تُنشأ له مسودة ولا يُعاد ملؤها."""
    return _with_visible_sources(user, Engagement.objects.filter(pk=engagement.pk)).exists()


def dismissal_problem(user, engagement, kind) -> str | None:
    """ما يمنع إغلاق البند الآن، أو None."""
    gap = _open_gaps(user, Engagement.objects.filter(pk=engagement.pk), kind).first()
    if gap is None:
        return _("هذا البند لم يعد في قائمة النواقص.")
    if gap.letter_id is not None:
        return _("لهذا الكتاب مسودة. احذفها أولاً ثم أغلق البند، وإن كانت مقدَّمة للاعتماد فأعدها إلى مُعدّها قبل حذفها.")
    return None


def listed_engagement(user, engagement_id, kind, *, lock=False) -> Engagement:
    """المهمة ضمن قائمة المستخدم، أو 404 لما خرج عنها ولنوع لا تعرفه القائمة."""
    if kind not in GapKind.values:
        raise Http404
    engagements = _listed(user)
    return get_object_or_404(engagements.select_for_update(of=("self",)) if lock else engagements, pk=engagement_id)


def dismiss_gap(engagement_id, kind, reason, *, actor, ip) -> GapDismissal:
    """يغلق بنداً لا كتاب له بسبب موثّق، فلا يُنشأ كتابه بعدها. السبب في صفه وحده، لا في الحدث."""
    if not actor.has_permission("correspondence.approve"):
        raise PermissionDenied
    reason = clean_reason(reason, _("سبب إغلاق البند إلزامي."))
    with transaction.atomic():
        engagement = listed_engagement(actor, engagement_id, kind, lock=True)
        if problem := dismissal_problem(actor, engagement, kind):
            raise ValidationError(problem)
        dismissal = GapDismissal.objects.create(engagement=engagement, kind=kind, reason=reason, by=actor)
        auditlog.record(
            "letter_gap_dismissed",
            actor=actor,
            ip=ip,
            object_type="GapDismissal",
            object_id=dismissal.pk,
            engagement_id=str(engagement.pk),
            engagement_number=engagement.engagement_number,
            kind=kind,
        )
    return dismissal


def _listed(user):
    """مهام القائمة: القسم كله، أو شعبة المسؤول وحدها ولو كان عضواً في فريق من غيرها."""
    scope = register_scope(user)
    engagements = Engagement.objects.filter(is_deleted=False)
    if scope == "all":
        return engagements
    # الشعبة الفارغة لا تطابق أحداً
    return engagements.filter(division=user.division) if scope == "division" and user.division else engagements.none()


def _open_gaps(user, engagements, kind):
    """مهام ينقصها هذا الكتاب ولم يُغلق بنده، و`letter_id` كتابها القائم غير المعتمد إن وُجد، رآه المستخدم أم لم يره."""
    letters = Entry.objects.filter(engagement=OuterRef("pk"), is_deleted=False).exclude(status=Status.CANCELLED)
    if kind == START:
        engagements = engagements.filter(started_at__isnull=False).exclude(status=EngagementStatus.CANCELLED)
        letters = letters.filter(kind=Kind.START)
    elif kind == END:
        engagements = _with_visible_sources(user, engagements)
        letters = letters.filter(kind=Kind.END)
    else:
        start = visible_entries(user).filter(engagement=OuterRef("pk"), kind=Kind.START, status__in=SIGNABLE_STATUSES)
        engagements = engagements.filter(Exists(start), status=EngagementStatus.CANCELLED)
        letters = letters.filter(purpose=Purpose.CANCELLATION)
    dismissed = GapDismissal.objects.filter(engagement=OuterRef("pk"), kind=kind)
    return engagements.filter(
        ~Exists(dismissed), ~Exists(letters.filter(status__in=SIGNABLE_STATUSES)), is_deleted=False
    ).annotate(letter_id=Subquery(letters.values("pk")[:1]))


def _with_visible_sources(user, engagements):
    """المهام التي صدر لها تقرير نتائج، ويرى المستخدم مصادر كتاب انتهائها كلها. وتقرير صدر قبل السجل بلا قيد لا يمنع."""
    if not user.has_permission("reports.view_all"):  # صلاحية التقرير نفسها
        return engagements.none()
    first = PeriodicReport.objects.issued_results().filter(engagement=OuterRef("pk")).by_issue()
    engagements = engagements.annotate(first_report=Subquery(first.values("pk")[:1])).filter(first_report__isnull=False)
    sources = (
        Q(engagement=OuterRef("pk"), kind=Kind.START, status__in=SIGNABLE_STATUSES),
        Q(report=OuterRef("first_report"), kind=Kind.REPORT),
    )
    for source in sources:  # لكل منهما قيد واحد على الأكثر
        engagements = engagements.filter(~Exists(Entry.objects.filter(source)) | Exists(visible_entries(user).filter(source)))
    return engagements
