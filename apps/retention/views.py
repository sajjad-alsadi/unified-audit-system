from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.retention import destruction
from apps.retention.models import DestructionRecord, DestructionRequest
from apps.retention.service import build_candidates


@require_permission("retention.review")
def register(request):
    data = build_candidates()
    eligible_engagements = sorted({row["engagement_number"] for row in data["candidates"]})
    return render(
        request,
        "retention/register.html",
        {
            "categories": data["categories"],
            "candidates": data["candidates"],
            "holds": data["holds"],
            "eligible_engagements": eligible_engagements,
            "generated_at": timezone.now(),
        },
    )


@require_permission("retention.review")
def requests_list(request):
    return render(
        request,
        "retention/requests.html",
        {
            "requests": DestructionRequest.objects.select_related("engagement", "requested_by", "approver", "executor"),
            "generated_at": timezone.now(),
        },
    )


@require_permission("retention.review")
def records_list(request):
    return render(
        request,
        "retention/records.html",
        {
            "records": DestructionRecord.objects.select_related("request", "executor", "approver", "requested_by"),
            "generated_at": timezone.now(),
        },
    )


@require_POST
@require_permission("retention.review")
def request_create(request, engagement_number):
    from apps.engagements.models import Engagement

    engagement = get_object_or_404(Engagement, engagement_number=engagement_number)
    try:
        destruction.create_batch_request(engagement, request.user, ip=client_ip(request))
    except Exception as error:
        messages.error(request, str(getattr(error, "message", error)))
        return redirect("retention:register")
    messages.success(request, _("تم إنشاء طلب الإتلاف بنجاح."))
    return redirect("retention:requests")


@require_POST
@require_permission("retention.approve_destruction")
def request_approve(request, pk):
    obj = get_object_or_404(DestructionRequest, pk=pk)
    try:
        destruction.approve_request(obj, request.user, ip=client_ip(request))
    except Exception as error:
        messages.error(request, str(getattr(error, "message", error)))
        return redirect("retention:requests")
    messages.success(request, _("تم اعتماد طلب الإتلاف."))
    return redirect("retention:requests")


@require_POST
@require_permission("retention.approve_destruction")
def request_reject(request, pk):
    obj = get_object_or_404(DestructionRequest, pk=pk)
    try:
        destruction.reject_request(
            obj, request.user, request.POST.get("rejection_reason", ""), ip=client_ip(request)
        )
    except Exception as error:
        messages.error(request, str(getattr(error, "message", error)))
        return redirect("retention:requests")
    messages.success(request, _("تم رفض طلب الإتلاف."))
    return redirect("retention:requests")


@require_POST
@require_permission("retention.review")
def request_execute(request, pk):
    obj = get_object_or_404(DestructionRequest, pk=pk)
    try:
        destruction.execute_request(obj, request.user, ip=client_ip(request))
    except Exception as error:
        messages.error(request, str(getattr(error, "message", error)))
        return redirect("retention:requests")
    messages.success(request, _("تم تنفيذ الإتلاف وتسجيله في سجل الإتلاف."))
    return redirect("retention:records")
