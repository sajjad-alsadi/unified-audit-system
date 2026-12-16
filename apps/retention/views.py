from django.shortcuts import render
from django.utils import timezone

from apps.accounts.permissions import require_permission
from apps.retention.service import build_candidates


@require_permission("retention.review")
def register(request):
    data = build_candidates()
    return render(
        request,
        "retention/register.html",
        {
            "categories": data["categories"],
            "candidates": data["candidates"],
            "holds": data["holds"],
            "generated_at": timezone.now(),
        },
    )
