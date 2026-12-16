from django.shortcuts import render
from django.utils import timezone

from apps.accounts.permissions import require_permission
from apps.ops.health import build_health


@require_permission("system.health_view")
def health(request):
    return render(
        request,
        "ops/health.html",
        {"components": build_health(), "generated_at": timezone.now()},
    )
