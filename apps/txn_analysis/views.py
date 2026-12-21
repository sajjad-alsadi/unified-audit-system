import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.permissions import require_permission
from apps.engagements.access import NON_TERMINAL_STATUSES, can_write_engagement, engagement_for_write
from apps.engagements.models import Engagement
from apps.txn_analysis import services
from apps.txn_analysis.forms import ExemptionConversionForm
from apps.txn_analysis.models import (
    SuggestedExemption,
    TxnBatch,
    TxnBatchState,
    TxnRule,
    TxnRuleCode,
)


def _scoped_batches(user):
    """دفعات المعاملات في المهام ضمن نطاق كتابة المستخدم فقط (ع-07)."""
    engagements = Engagement.objects.filter(is_deleted=False, txn_batches__isnull=False).distinct()
    allowed = [engagement.pk for engagement in engagements if can_write_engagement(user, engagement)]
    return TxnBatch.objects.filter(engagement__in=allowed)


def _writable_engagements(user):
    candidates = Engagement.objects.filter(is_deleted=False, status__in=NON_TERMINAL_STATUSES).order_by(
        "-engagement_year", "sequence"
    )
    return [engagement for engagement in candidates if can_write_engagement(user, engagement)]


@login_required
@require_permission("finding.write")
def rule_list(request):
    rules = TxnRule.objects.select_related("created_by", "approved_by")
    return render(
        request,
        "txn_analysis/rule_list.html",
        {"rules": rules, "rule_codes": TxnRuleCode.choices},
    )


@login_required
@require_POST
@require_permission("finding.write")
def rule_create(request):
    code = request.POST.get("code")
    if code not in TxnRuleCode.values:
        messages.error(request, _("رمز القاعدة غير معروف."))
        return redirect("txn_analysis:rule_list")
    try:
        amount_threshold = request.POST.get("amount_threshold") or None
        business_start = request.POST.get("business_start") or None
        business_end = request.POST.get("business_end") or None
        parent_id = request.POST.get("parent_id") or None
        fields = {
            "amount_threshold": amount_threshold,
            "business_start": business_start,
            "business_end": business_end,
            "weekend_days": request.POST.get("weekend_days") or "4,5",
            "timezone_name": request.POST.get("timezone_name") or "Asia/Baghdad",
        }
        if parent_id:
            parent = get_object_or_404(TxnRule, pk=parent_id, code=code)
            rule = services.new_rule_version(parent, request.user)
            for key, value in fields.items():
                if value not in (None, ""):
                    setattr(rule, key, value)
            rule.save()
        else:
            if TxnRule.objects.filter(code=code).exists():
                raise ValidationError(_("القاعدة موجودة — أي تعديل يعني إصداراً جديداً من القاعدة المعتمدة."))
            rule = TxnRule.objects.create(code=code, created_by=request.user, **fields)
    except ValidationError as exc:
        messages.error(request, str(exc.message if hasattr(exc, "message") else exc))
        return redirect("txn_analysis:rule_list")
    messages.success(request, _("أُنشئ إصدار القاعدة كمسودة معطّلة — يفعّل الاعتماد.")) 
    return redirect("txn_analysis:rule_list")


@login_required
@require_POST
@require_permission("finding.approve")
def rule_approve(request, pk):
    rule = get_object_or_404(TxnRule, pk=pk)
    try:
        services.approve_rule(rule, request.user)
    except ValidationError as exc:
        messages.error(request, str(exc.message if hasattr(exc, "message") else exc))
    else:
        messages.success(request, _("اعتُمدت القاعدة وتفعّلت — لا تُعدَّل بعدها إلا بإصدار جديد."))
    return redirect("txn_analysis:rule_list")


@login_required
@require_POST
@require_permission("finding.approve")
def rule_disable(request, pk):
    rule = get_object_or_404(TxnRule, pk=pk)
    try:
        services.disable_rule(rule, request.user)
    except ValidationError as exc:
        messages.error(request, str(exc.message if hasattr(exc, "message") else exc))
    else:
        messages.success(request, _("عُطّلت القاعدة."))
    return redirect("txn_analysis:rule_list")


@login_required
@require_permission("finding.write")
def batch_list(request):
    batches = _scoped_batches(request.user).select_related("engagement", "created_by")
    return render(request, "txn_analysis/batch_list.html", {"batches": batches})


@login_required
@require_permission("finding.write")
def import_create(request):
    engagements = _writable_engagements(request.user)
    if request.method == "POST":
        engagement_id = request.POST.get("engagement")
        file = request.FILES.get("txn_file")
        if not engagement_id or file is None:
            messages.error(request, _("المهمة وملف المعاملات مطلوبان."))
            return redirect("txn_analysis:import_create")
        try:
            engagement = engagement_for_write(request.user, uuid.UUID(str(engagement_id)))
        except (ValueError, Http404):
            messages.error(request, _("المهمة غير موجودة."))
            return redirect("txn_analysis:import_create")
        try:
            batch = services.preview_batch(engagement, file, request.user)
        except ValidationError as exc:
            messages.error(request, str(exc.message if hasattr(exc, "message") else exc))
            return redirect("txn_analysis:import_create")
        messages.success(request, _("أُنجزت المعاينة — راجع الصفوف قبل الالتزام."))
        return redirect("txn_analysis:batch_detail", pk=batch.pk)
    return render(request, "txn_analysis/import_form.html", {"engagements": engagements})


@login_required
@require_permission("finding.write")
def batch_detail(request, pk):
    batch = get_object_or_404(
        _scoped_batches(request.user).select_related("engagement", "created_by", "committed_by"), pk=pk
    )
    exemptions = SuggestedExemption.objects.filter(batch=batch).select_related("record", "converted_finding")
    failed_rows = [row for row in batch.parsed_rows if row["errors"]]
    warning_rows = [row for row in batch.parsed_rows if row.get("warnings")]
    return render(
        request,
        "txn_analysis/batch_detail.html",
        {
            "batch": batch,
            "exemptions": exemptions,
            "failed_rows": failed_rows,
            "warning_rows": warning_rows,
            "can_commit": batch.state == TxnBatchState.PREVIEWED and not batch.rows_failed,
        },
    )


@login_required
@require_POST
@require_permission("finding.write")
def batch_commit(request, pk):
    batch = get_object_or_404(_scoped_batches(request.user), pk=pk)
    engagement_for_write(request.user, batch.engagement_id)
    try:
        created, exemptions_count = services.commit_batch(batch, request.user)
    except ValidationError as exc:
        messages.error(request, str(exc.message if hasattr(exc, "message") else exc))
        return redirect("txn_analysis:batch_detail", pk=batch.pk)
    messages.success(
        request,
        _("التُزمت الدفعة: %(rows)s سجلاً و%(exemptions)s استثناءً مقترحاً.")
        % {"rows": created, "exemptions": exemptions_count},
    )
    return redirect("txn_analysis:batch_detail", pk=batch.pk)


@login_required
@require_POST
@require_permission("finding.write")
def exemption_convert(request, pk):
    """تحويل استثناء إلى ملاحظة مسودة بعد تصنيف صريح من المستخدم (ع-08).

    الضغط على زر التحويل في صفحة الدفعة يعرض نموذج التصنيف (بلا قيم مسبقة)، وإرسال النموذج ينشئ
    الملاحظة بالقيم المُدخلة وحدها. فحوص الكتابة على الملاحظات والمهمة تسبق العرض والحفظ.
    """
    exemption = get_object_or_404(
        SuggestedExemption.objects.select_related("record", "batch"),
        pk=pk,
        batch__in=_scoped_batches(request.user),
    )
    engagement = engagement_for_write(request.user, exemption.record.engagement_id)
    if exemption.converted_finding_id is not None:
        messages.error(request, _("الاستثناء محوَّل مسبقاً إلى ملاحظة مسودة."))
        return redirect("txn_analysis:batch_detail", pk=exemption.batch_id)
    form = ExemptionConversionForm(request.POST if "classify" in request.POST else None)
    if form.is_bound and form.is_valid():
        try:
            finding = services.convert_exemption(exemption, request.user, classification=form.cleaned_data)
        except ValidationError as exc:
            messages.error(request, str(exc.message if hasattr(exc, "message") else exc))
            return redirect("txn_analysis:batch_detail", pk=exemption.batch_id)
        messages.success(
            request,
            _("حُوِّل الاستثناء إلى ملاحظة مسودة %s للمراجعة البشرية.") % finding.finding_number,
        )
        return redirect("findings:finding_detail", finding.pk)
    return render(
        request,
        "txn_analysis/exemption_convert.html",
        {"exemption": exemption, "engagement": engagement, "form": form},
    )
