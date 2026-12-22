import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.permissions import require_permission
from apps.core.editor import rejected, render_editor, saved
from apps.core.pagination import paginate
from apps.engagements.access import can_write_engagement, engagement_for_write
from apps.engagements.models import Engagement
from apps.sampling import services
from apps.sampling.models import SamplingMethod, SamplingRun, SamplingSizeMethod


def _scoped_runs(user):
    """سجلات العينات في المهام ضمن نطاق المستخدم فقط (عضوية أو الشعبة نفسها أو مدير القسم؛ ع-07)."""
    engagements = Engagement.objects.filter(is_deleted=False, sampling_runs__isnull=False).distinct()
    allowed = [engagement.pk for engagement in engagements if can_write_engagement(user, engagement)]
    return SamplingRun.objects.filter(engagement__in=allowed)


@login_required
@require_permission("sampling.execute")
def run_list(request):
    runs = _scoped_runs(request.user).select_related("engagement", "executed_by")
    engagement_pk = request.GET.get("engagement")
    if engagement_pk:
        # ن-45: معرّف مهمة غير صالح يعطي قائمة فارغة لا خطأ 500
        try:
            runs = runs.filter(engagement__pk=uuid.UUID(str(engagement_pk)))
        except ValueError:
            runs = runs.none()
    page_obj, querystring = paginate(request, runs)
    return render(
        request,
        "sampling/run_list.html",
        {"runs": page_obj, "page_obj": page_obj, "querystring": querystring},
    )


@login_required
@require_permission("sampling.execute")
def run_create(request, engagement_pk):
    engagement = engagement_for_write(request.user, engagement_pk)
    if request.method == "POST":
        file = request.FILES.get("community_file")
        if file is None:
            return rejected(request, _("ملف المجتمع مطلوب."), redirect("sampling:run_create", engagement_pk=engagement.pk))
        try:
            run = services.execute_run(
                request.user,
                engagement,
                method=request.POST.get("method"),
                population_file=file,
                sample_size=request.POST.get("sample_size"),
                population_source=request.POST.get("population_source") or "",
                confidence_level=request.POST.get("confidence_level") or None,
                margin_of_error=request.POST.get("margin_of_error") or None,
                size_method=request.POST.get("size_method") or "",
            )
        except ValidationError as exc:
            return rejected(request, "، ".join(exc.messages), redirect("sampling:run_create", engagement_pk=engagement.pk))
        except ValueError:  # ترميز غير UTF-8 مثلاً: نص الاستثناء الخام لا يُعرض للمستخدم
            return rejected(request, _("تعذّرت قراءة ملف csv — قد يكون تالفاً أو بصيغة غير مدعومة."), redirect("sampling:run_create", engagement_pk=engagement.pk))
        messages.success(request, _("نُفِّذت العينة وحُفظ السجل إلحاقياً غير قابل للتعديل."))
        return saved(request, redirect("sampling:run_detail", pk=run.pk))
    return render_editor(
        request,
        "sampling/run_form.html",
        {
            "engagement": engagement,
            "method_choices": SamplingMethod.choices,
            "size_method_choices": SamplingSizeMethod.choices,
        },
    )


@login_required
@require_permission("sampling.execute")
def run_detail(request, pk):
    run = get_object_or_404(
        _scoped_runs(request.user).select_related("engagement", "executed_by"), pk=pk
    )
    return render(
        request,
        "sampling/run_detail.html",
        {
            "run": run,
            "items": run.items.all(),
            # كل تشغيلات المهمة ظاهرة للمراجع: لا يُخفى تشغيل سابق أعيد بملف معدّل (م-47)
            "engagement_run_count": SamplingRun.objects.filter(engagement_id=run.engagement_id).count(),
        },
    )


@login_required
@require_POST
@require_permission("sampling.execute")
def run_reproduce(request, pk):
    """يعيد الاختيار من ملف المجتمع المرفوع بالبذرة المخزّنة ويقارنه بالعينة المخزّنة (م-46)."""
    run = get_object_or_404(_scoped_runs(request.user), pk=pk)
    if run.method != SamplingMethod.STATISTICAL:
        messages.error(request, _("إعادة الإنتاج متاحة للأسلوب الإحصائي فقط."))
        return redirect("sampling:run_detail", pk=run.pk)
    file = request.FILES.get("community_file")
    if file is None:
        messages.error(request, _("ملف المجتمع مطلوب."))
        return redirect("sampling:run_detail", pk=run.pk)
    try:
        matches = services.verify_reproduction(run, file)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("sampling:run_detail", pk=run.pk)
    if matches:
        messages.success(request, _("أعادت الخوارزمية %s نفس العينة من نفس البذرة.") % run.algorithm_version)
    else:
        messages.error(request, _("اختلف ترتيب الخوارزمية %s عن المخزَّن — يلزم مراجعة.") % run.algorithm_version)
    return redirect("sampling:run_detail", pk=run.pk)
