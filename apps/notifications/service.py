import logging
import smtplib
import uuid

from django.conf import settings
from django.core.mail import get_connection, send_mail
from django.db import transaction
from django.db.models import Q
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.notifications.models import EMAIL_EVENTS, Event, Notification, NotificationPreference

logger = logging.getLogger(__name__)

# مهلة اتصال SMTP بالثواني: بلا مهلة يعلّق خادم بريد بطيء طلب المستخدم وعامل gunicorn معه (ن-41).
DEFAULT_EMAIL_TIMEOUT = 10


def _email_timeout():
    return getattr(settings, "EMAIL_TIMEOUT", None) or DEFAULT_EMAIL_TIMEOUT


def _active(user):
    return bool(user is not None and user.is_active and not getattr(user, "is_deleted", False))

TARGET_URL_NAMES = {
    "finding": "findings:finding_detail",
    "task": None,
    "engagement": "engagements:engagement_detail",
    "report": "reports:report_detail",
    "plan": "planning:plan_detail",
    "account": "accounts:profile",
    "access_request": "accounts:admin_access_requests",
    "workpaper": "workpapers:workpaper_detail",
    "destruction": "retention:requests",
    "entity": "universe:entity_detail",
    "user": "accounts:admin_users",
    "correspondence": "correspondence:entry_detail",
}


def reference_for(notification):
    if notification.target_type == "finding" and notification.target_id:
        from apps.findings.models import Finding

        finding = Finding.objects.filter(pk=notification.target_id).first()
        return finding.finding_number if finding else ""
    if notification.target_type == "task" and notification.target_id:
        from apps.tasks.models import Task

        task = Task.objects.filter(pk=notification.target_id).select_related("engagement").first()
        return task.engagement.engagement_number if task else ""
    if notification.target_type == "engagement" and notification.target_id:
        from apps.engagements.models import Engagement

        engagement = Engagement.objects.filter(pk=notification.target_id).first()
        return engagement.engagement_number if engagement else ""
    if notification.target_type == "report" and notification.target_id:
        from apps.reports.models import PeriodicReport

        report = PeriodicReport.objects.filter(pk=notification.target_id).first()
        return report.number_label if report else ""
    if notification.target_type == "destruction" and notification.target_id:
        from apps.retention.models import DestructionRequest

        row = DestructionRequest.objects.filter(pk=notification.target_id).first()
        return row.engagement_number if row else ""
    if notification.target_type == "access_request" and notification.target_id:
        from apps.accounts.models import AccessRequest

        row = AccessRequest.objects.filter(pk=notification.target_id).first()
        return row.reference if row else ""
    if notification.target_type == "plan" and notification.target_id:
        from apps.planning.models import AnnualPlan

        plan = AnnualPlan.objects.filter(pk=notification.target_id).first()
        return str(plan.year) if plan else ""
    if notification.target_type == "entity" and notification.target_id:
        from apps.universe.models import AuditableEntity

        entity = AuditableEntity.objects.filter(pk=notification.target_id).first()
        return entity.code if entity else ""
    if notification.target_type == "user" and notification.target_id:
        from apps.accounts.models import User

        user = User.objects.filter(pk=notification.target_id).first()
        return user.username if user else ""
    if notification.target_type == "correspondence" and notification.target_id:
        from apps.correspondence.models import Entry

        # العدد وحده: الموضوع والجهة لا يخرجان من القيد
        entry = Entry.objects.filter(pk=notification.target_id).first()
        return entry.reference if entry else ""
    return ""


def base_url():
    configured = getattr(settings, "NOTIFICATIONS_BASE_URL", "")
    if configured:
        return configured.rstrip("/")
    host = settings.ALLOWED_HOSTS[0] if settings.ALLOWED_HOSTS else "localhost"
    if host in {"*", ""}:
        host = "localhost"
    return f"https://{host}"


def target_url(notification):
    if notification.target_type == "task" and notification.target_id:
        # لا صفحة لمهمة فرعية بذاتها: يُفتح تبويب «المهام» في مهمة التدقيق التي تتبعها
        from apps.engagements.tabs import tab_url
        from apps.tasks.models import Task

        engagement_id = Task.objects.filter(pk=notification.target_id).values_list("engagement_id", flat=True).first()
        return tab_url(engagement_id, "tasks") if engagement_id else ""
    url_name = TARGET_URL_NAMES.get(notification.target_type)
    if url_name and notification.target_id:
        try:
            if notification.target_type in {"finding", "entity", "engagement", "report", "plan", "workpaper", "correspondence"}:
                return reverse(url_name, args=[notification.target_id])
            return reverse(url_name)
        except NoReverseMatch:
            logger.warning("notifications: failed to resolve target url %s", notification.target_type)
    return ""


def send_emails(notifications, *, reference=""):
    pending = [
        n
        for n in notifications
        if n.event_code in EMAIL_EVENTS and n.emailed_at is None and _active(n.recipient)
    ]
    if not pending:
        return
    base = base_url()
    connection = get_connection(timeout=_email_timeout())
    for notification in pending:
        subject = _("تنبيه من نظام التدقيق الموحّد") + f": {notification.title}"
        link = target_url(notification)
        item_reference = reference or reference_for(notification)
        lines = [
            _("لديك تنبيه جديد في نظام التدقيق الموحّد."),
            f"{_('الحدث')}: {notification.title}",
        ]
        if item_reference:
            lines.append(f"{_('المرجع')}: {item_reference}")
        if link:
            lines.append(f"{_('الرابط')}: {base}{link}")
        lines.append(_("هذه رسالة آلية عامة ولا تتضمن تفاصيل الملاحظات أو الأدلة."))
        try:
            send_mail(
                subject=subject,
                message="\n".join(lines),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[notification.recipient.email],
                fail_silently=False,
                connection=connection,
            )
        except (smtplib.SMTPException, OSError):
            logger.warning("notifications: email delivery failed for %s", notification.id, exc_info=True)
            continue
        notification.emailed_at = timezone.now()
        notification.save(update_fields=["emailed_at"])


def notify_security(*, target_user=None, reference="", detail=""):
    from apps.accounts.models import User

    recipients = list(
        User.objects.filter(role__code="head", is_active=True, is_deleted=False).distinct()
    )
    if target_user is not None and getattr(target_user, "division", ""):
        division_heads = [
            user for user in recipients if user.division == target_user.division
        ]
        if division_heads:
            recipients = division_heads
    return notify(
        Event.SECURITY_ALERT,
        recipients=recipients,
        target_type="user",
        target_id=target_user.id if target_user else "",
        reference=reference,
    )


def _muted_user_ids(event_code, recipients):
    """معرّفات المستخدمين الذين أسكتوا هذا النوع من التنبيهات (الأمنية لا تُسكَت)."""
    if event_code == Event.SECURITY_ALERT:
        return set()
    ids = [user.pk for user in recipients if getattr(user, "pk", None)]
    if not ids:
        return set()
    return {
        user_id
        for user_id, disabled in NotificationPreference.objects.filter(user_id__in=ids).values_list(
            "user_id", "disabled_events"
        )
        if event_code in (disabled or [])
    }


def _occurrence(due_date, occurrence_key):
    """مفتاح الحدوث: الصريح أولاً، ثم التاريخ للمؤرَّخة (سلوك القيد القديم)، وإلا "" (الحدوث الوحيد للهدف)."""
    if occurrence_key:
        return str(occurrence_key)[:64]
    return due_date.isoformat() if due_date else ""


def notify(
    event_code, *, recipients, target_type="", target_id="", due_date=None, reference="", force=False, occurrence_key=""
):
    created = []
    muted = _muted_user_ids(event_code, recipients)
    key = _occurrence(due_date, occurrence_key)
    for user in recipients:
        if user is None or user.pk is None or user._state.adding:
            continue
        if not _active(user):  # الحسابات المعطلة أو المحذوفة لا تتلقى تنبيهات ولا بريداً (ن-41)
            continue
        if user.pk in muted:
            continue
        target = str(target_id) if target_id else ""
        if force:
            created.append(
                Notification.objects.create(
                    recipient=user,
                    event_code=event_code,
                    target_type=target_type,
                    target_id=target,
                    due_date=due_date,
                    occurrence_key=f"force:{uuid.uuid4().hex}",
                )
            )
            continue
        notification, created_flag = Notification.objects.get_or_create(
            recipient=user,
            event_code=event_code,
            target_type=target_type,
            target_id=target,
            occurrence_key=key,
            defaults={"due_date": due_date},
        )
        if created_flag:
            created.append(notification)
    # البريد لا يُسترجع: يُرسل بعد ثبات المعاملة فقط، فلا يصل تنبيه عن تغيير تراجع (ن-41)
    if created:
        transaction.on_commit(lambda: send_emails(created, reference=reference))
    return created


def _eligible(users, *, actor):
    """مستلمون فعّالون فريدون عدا المنفِّذ (لا يُنبَّه أحد بفعله)."""
    unique = {}
    for user in users:
        if user is None or not user.is_active or getattr(user, "is_deleted", False):
            continue
        if actor is not None and user.pk == actor.pk:
            continue
        unique[user.pk] = user
    return list(unique.values())


def _users_with_roles(*role_codes):
    from apps.accounts.models import User

    return list(User.objects.filter(role__code__in=role_codes, is_active=True, is_deleted=False).distinct())


def _users_with_permission(code):
    from apps.accounts.models import User, users_with_permission_q

    return list(User.objects.filter(users_with_permission_q(code), is_active=True, is_deleted=False).distinct())


def _report_note(event_code, report, recipients, *, actor, audit_event):
    return notify(
        event_code,
        recipients=_eligible(recipients, actor=actor),
        target_type="report",
        target_id=report.pk,
        reference=report.number_label,
        occurrence_key=audit_event.pk,
    )


def notify_report_submitted(report, *, actor, audit_event):
    """تقرير قُدِّم للمراجعة: ينبَّه أصحاب صلاحية اعتماد التقرير."""
    return _report_note(Event.REPORT_SUBMITTED, report, _users_with_permission("report.approve"), actor=actor, audit_event=audit_event)


def notify_report_returned(report, *, actor, audit_event):
    """إرجاع التقرير إلى المسودة: ينبَّه معدّه."""
    return _report_note(Event.REPORT_RETURNED, report, [report.created_by], actor=actor, audit_event=audit_event)


def notify_report_approved(report, *, actor, audit_event):
    """اعتماد التقرير: ينبَّه معدّه ومديرو القسم."""
    return _report_note(
        Event.REPORT_APPROVED, report, [report.created_by, *_users_with_roles("head")], actor=actor, audit_event=audit_event
    )


def notify_report_issued(report, *, actor, audit_event):
    """إصدار التقرير أو تصحيحه: ينبَّه فريق التدقيق كله (دون عميل التدقيق ومدير النظام)."""
    return _report_note(
        Event.REPORT_ISSUED, report, _users_with_roles("head", "supervisor", "auditor", "viewer"), actor=actor, audit_event=audit_event
    )


def notify_report_distributed(report, *, actor, audit_event):
    """تسجيل توزيع التقرير: ينبَّه مديرو القسم الآخرون."""
    return _report_note(Event.REPORT_DISTRIBUTED, report, _users_with_roles("head"), actor=actor, audit_event=audit_event)


def notify_report_correction_submitted(report, approvers, *, actor, audit_event):
    """تصحيح قُدّم: ينبَّه من يجوز لهم اعتماده الآن."""
    return _report_note(Event.REPORT_CORRECTION_SUBMITTED, report, approvers, actor=actor, audit_event=audit_event)


def notify_report_correction_decided(correction, *, actor, audit_event):
    """اعتُمد التصحيح أو رُفض: ينبَّه مقدّمه ما دام يرى التقرير."""
    submitter = correction.submitted_by
    recipients = [submitter] if submitter.has_permission("reports.view_all") else []
    return _report_note(Event.REPORT_CORRECTION_DECIDED, correction.report, recipients, actor=actor, audit_event=audit_event)


def _plan_note(event_code, plan, recipients, *, actor, audit_event):
    return notify(
        event_code,
        recipients=_eligible(recipients, actor=actor),
        target_type="plan",
        target_id=plan.pk,
        reference=str(plan.year),
        occurrence_key=audit_event.pk,
    )


def notify_plan_approved(plan, *, actor, audit_event):
    """اعتماد الخطة السنوية (داخلياً أو بقرار الإدارة العليا): بثّ لكل المستخدمين الفعّالين عدا عميل التدقيق."""
    from apps.accounts.models import User

    everyone = User.objects.filter(is_active=True, is_deleted=False).exclude(role__code="auditee")
    return _plan_note(Event.PLAN_APPROVED, plan, list(everyone), actor=actor, audit_event=audit_event)


def notify_plan_changed(plan, *, actor, audit_event):
    """تعديل الملحق التشغيلي للخطة: ينبَّه مدير القسم ومشرفو الشعب."""
    return _plan_note(Event.PLAN_CHANGED, plan, _users_with_roles("head", "supervisor"), actor=actor, audit_event=audit_event)


def notify_workpaper_submitted(workpaper, *, actor, audit_event):
    """ورقة عمل قُدِّمت للمراجعة: ينبَّه مشرف مهمة التدقيق."""
    engagement = workpaper.procedure.work_program.engagement
    return notify(
        Event.WORKPAPER_SUBMITTED,
        recipients=_eligible([engagement.lead_supervisor], actor=actor),
        target_type="workpaper",
        target_id=workpaper.pk,
        reference=engagement.engagement_number,
        occurrence_key=audit_event.pk,
    )


def notify_workpaper_decision(workpaper, *, actor, audit_event):
    """مراجعة ورقة العمل (اعتماد أو إرجاع): ينبَّه معدّها."""
    engagement = workpaper.procedure.work_program.engagement
    return notify(
        Event.WORKPAPER_RETURNED,
        recipients=_eligible([workpaper.prepared_by], actor=actor),
        target_type="workpaper",
        target_id=workpaper.pk,
        reference=engagement.engagement_number,
        occurrence_key=audit_event.pk,
    )


def notify_finding_decision(finding, *, actor, audit_event):
    """اعتماد الملاحظة أو إرجاعها للتعديل: ينبَّه معدّها."""
    return notify(
        Event.FINDING_DECISION,
        recipients=_eligible([finding.prepared_by], actor=actor),
        target_type="finding",
        target_id=finding.pk,
        reference=finding.finding_number,
        occurrence_key=audit_event.pk,
    )


def notify_response_decision(finding, *, actor, audit_event):
    """مراجعة رد الإدارة: ينبَّه عملاء التدقيق **في جهة الملاحظة وحدها** ومعدّ الملاحظة (عزل جهة `auditee`)."""
    from apps.accounts.models import User

    entity_id = finding.engagement.linked_entity_id
    auditees = (
        list(User.objects.filter(role__code="auditee", entity_id=entity_id, is_active=True, is_deleted=False))
        if entity_id
        else []
    )
    return notify(
        Event.RESPONSE_DECISION,
        recipients=_eligible([*auditees, finding.prepared_by], actor=actor),
        target_type="finding",
        target_id=finding.pk,
        reference=finding.finding_number,
        occurrence_key=audit_event.pk,
    )


def notify_destruction_step(destruction_request, step, *, actor):
    """خطوة إتلاف (طلب/اعتماد/رفض/تنفيذ): المعتمِد المختص عند الطلب، ومقدِّم الطلب (والمعتمِد عند التنفيذ) بعده.
    المفتاح من الخطوة ومعرّف الطلب (لكل خطوة حدوث واحد)."""
    if step == "request":
        recipients = _users_with_permission("retention.approve_destruction")
    elif step == "execute":
        recipients = [destruction_request.requested_by, destruction_request.approver]
    else:
        recipients = [destruction_request.requested_by]
    return notify(
        Event.DESTRUCTION_STEP,
        recipients=_eligible(recipients, actor=actor),
        target_type="destruction",
        target_id=destruction_request.pk,
        reference=destruction_request.engagement_number,
        occurrence_key=f"{step}:{destruction_request.pk}",
    )


def notify_mfa_reset(target, *, actor, audit_event):
    """إعادة ضبط المصادقة الثنائية: ينبَّه صاحب الحساب نفسه (كشف إعادة ضبط غير متوقعة). نص عام بلا تفاصيل ولا سبب."""
    return notify(
        Event.MFA_RESET,
        recipients=_eligible([target], actor=actor),
        target_type="account",
        target_id=target.pk,
        occurrence_key=audit_event.pk,
    )


def notify_account_unlocked(target, *, actor, audit_event):
    """فتح قفل حساب: ينبَّه صاحبه."""
    return notify(
        Event.ACCOUNT_UNLOCKED,
        recipients=_eligible([target], actor=actor),
        target_type="account",
        target_id=target.pk,
        occurrence_key=audit_event.pk,
    )


def notify_access_request(row, *, actor, audit_event, created=False):
    """طلب وصول: عند الإنشاء ينبَّه أصحاب إدارة المستخدمين (المعتمِد الثاني)، وبعد ذلك مقدِّم الطلب (عدا المنفِّذ)."""
    recipients = _users_with_permission("users.manage") if created else [row.requested_by]
    return notify(
        Event.ACCESS_REQUEST,
        recipients=_eligible(recipients, actor=actor),
        target_type="access_request",
        target_id=row.pk,
        reference=row.reference,
        occurrence_key=audit_event.pk,
    )


def notify_task_assigned(task, *, actor, audit_event):
    """إسناد مهمة فرعية: ينبَّه المكلَّف الجديد. يُستدعى داخل معاملة الإجراء بعد تسجيل حدث التدقيق."""
    return notify(
        Event.TASK_ASSIGNED,
        recipients=_eligible([task.assignee], actor=actor),
        target_type="task",
        target_id=task.pk,
        reference=task.engagement.engagement_number,
        occurrence_key=audit_event.pk,
    )


def notify_task_status_changed(task, *, actor, audit_event):
    """تغيّر حالة مهمة: ينبَّه مشرف المهمة والمكلَّف عدا المنفِّذ."""
    return notify(
        Event.TASK_STATUS_CHANGED,
        recipients=_eligible([task.engagement.lead_supervisor, task.assignee], actor=actor),
        target_type="task",
        target_id=task.pk,
        reference=task.engagement.engagement_number,
        occurrence_key=audit_event.pk,
    )


def notify_engagement_member(member, *, actor, audit_event):
    """إسناد عضو إلى مهمة تدقيق أو سحبه منها: ينبَّه العضو المعني وحده."""
    return notify(
        Event.ENGAGEMENT_MEMBER,
        recipients=_eligible([member.user], actor=actor),
        target_type="engagement",
        target_id=member.engagement_id,
        reference=member.engagement.engagement_number,
        occurrence_key=audit_event.pk,
    )


def retry_pending_emails(limit=200):
    pending = list(
        Notification.objects.filter(
            emailed_at__isnull=True,
            event_code__in=EMAIL_EVENTS,
            is_deleted=False,
            recipient__is_active=True,
            recipient__is_deleted=False,
        ).select_related("recipient")[:limit]
    )
    send_emails(pending, reference="")
    return sum(1 for notification in pending if notification.emailed_at is not None)


def _who_see(entry, users, *, actor=None):
    from apps.correspondence.access import visible_entries

    return [user for user in _eligible(users, actor=actor) if visible_entries(user).filter(pk=entry.pk).exists()]


def _correspondence_note(event_code, entry, recipients, *, actor=None, occurrence_key, due_date=None):
    """تنبيه عن قيد لمن يراه الآن وحده، فلا يصل رابط يعيد 404؛ وبلا موضوع ولا جهة. لا يقفل صفاً، فهو بعد أول حدث."""
    return notify(
        event_code,
        recipients=_who_see(entry, recipients, actor=actor),
        target_type="correspondence",
        target_id=entry.pk,
        due_date=due_date,
        reference=entry.reference,
        occurrence_key=occurrence_key,
    )


def notify_correspondence_pending(entry, *, actor, audit_event):
    """كتاب قُدِّم أو رُوجع: ينبَّه من ينتظره الآن، وهو المراجع المطلوب ما لم يراجع، ثم من يجوز له اعتماده."""
    from apps.correspondence.outgoing import approval_problem

    if entry.review_requested_from_id and not entry.reviewed_by_id:
        recipients = [entry.review_requested_from]
    else:
        recipients = [user for user in _users_with_permission("correspondence.approve") if approval_problem(entry, user) is None]
    return _correspondence_note(Event.CORRESPONDENCE_PENDING, entry, recipients, actor=actor, occurrence_key=audit_event.pk)


def notify_correspondence_decided(entry, *, actor, audit_event):
    """كتاب أُعيد إلى مسودة أو اعتُمد: ينبَّه من أنشأه وكل من شارك في إعداده."""
    participants = [row.user for row in entry.participants.select_related("user")]
    return _correspondence_note(
        Event.CORRESPONDENCE_DECIDED, entry, [entry.created_by, *participants], actor=actor, occurrence_key=audit_event.pk
    )


def notify_correspondence_referred(entry, *, actor):
    """وارد أُحيل: ينبَّه المُحال إليه، لا من أحال إلى نفسه."""
    return _referral_note(Event.CORRESPONDENCE_REFERRED, entry, _current_assignee(entry), actor=actor)


def notify_correspondence_due(entry):
    """مهلة الإحالة القائمة غداً: ينبَّه المُحال إليه."""
    return _referral_note(Event.CORRESPONDENCE_DUE, entry, _current_assignee(entry))


def notify_correspondence_overdue(entry):
    """مضت مهلة الإحالة القائمة: ينبَّه المُحال إليه ومن أحاله، ومن أحال إلى نفسه مرة واحدة.

    فإن لم يبق منهما من يصله التنبيه فالمدير ومعاونه، ما لم تكن الإحالة نفسها قد نبّهت أحداً. ومن أسكته وصله باختياره.
    """
    recipients = _who_see(entry, [*_current_assignee(entry), entry.current_referral.referred_by])
    if not recipients and not _overdue_told(entry):
        recipients = _users_with_permission("correspondence.approve")
    return _referral_note(Event.CORRESPONDENCE_OVERDUE, entry, recipients)


def _overdue_told(entry) -> bool:
    """هل نبّه تجاوز هذه الإحالة أحداً في مسح سابق؟"""
    return Notification.objects.filter(
        event_code=Event.CORRESPONDENCE_OVERDUE, target_id=str(entry.pk), occurrence_key=str(entry.current_referral_id)
    ).exists()


def _referral_note(event_code, entry, recipients, *, actor=None):
    """مفتاحه معرّف الإحالة ومهلتها جزء ثابت منها، فكل إحالة تنبّه من جديد ولو بالموظف والتاريخ نفسيهما."""
    referral = entry.current_referral
    return _correspondence_note(
        event_code, entry, recipients, actor=actor, occurrence_key=referral.pk, due_date=referral.due_on
    )


def _current_assignee(entry):
    """المُحال إليه إن بقي في الشعبة التي أُحيل إليه فيها، ولو رأى القيد بصفة أخرى."""
    from apps.correspondence.access import is_current_assignee

    assignee = entry.current_referral.assignee
    return [assignee] if is_current_assignee(assignee, entry) else []


def own_notifications(user, *, unread=False):
    """تنبيهات المستخدم كما تظهر له الآن: بلا تنبيه عن قيد بريد لم يعد يراه (§10 و§14 من correspondence.md).

    للقائمة والعدّاد والتعليم كمقروء معاً، فلا يدل أي منها على ما حُجب. وقيود الدفعة كلها باستعلام رؤية واحد؛
    و`unread` يحصر الدفعة في غير المقروء، فلا تكبر مع ما تراكم من مقروء.
    """
    from apps.correspondence.access import visible_ids

    notifications = Notification.objects.filter(recipient=user, is_deleted=False)
    if unread:
        notifications = notifications.filter(read_at__isnull=True)
    mail = notifications.filter(target_type="correspondence")
    targets = set(mail.order_by().values_list("target_id", flat=True).distinct())
    if not targets:
        return notifications
    visible = [str(pk) for pk in visible_ids(user, targets)]
    return notifications.exclude(~Q(target_id__in=visible), target_type="correspondence")


def correspondence_deleted(entry):
    """كتاب حُذف: تنبيهاته غير المقروءة تُعلَّم مقروءة، لأن رابطها يعيد 404. يُستدعى قبل أول حدث للمستدعي."""
    notes = Notification.objects.filter(target_type="correspondence", target_id=str(entry.pk), read_at__isnull=True)
    notes.update(read_at=timezone.now())
