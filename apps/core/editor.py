"""عرض نموذج النافذة بنفس تحقق الصفحة وصلاحياتها."""
from django.http import JsonResponse
from django.shortcuts import render
from django.utils.cache import patch_vary_headers


def is_editor(request):
    return request.headers.get("X-UAS-Editor") == "1"


def render_editor(request, template, context):
    if is_editor(request):
        context = {**context, "editor_base": "layouts/_editor.html"}
    response = render(request, template, context)
    patch_vary_headers(response, ["X-UAS-Editor"])
    return response


def saved(request, redirect_response):
    """تُستدعى بعد النجاح فقط، فلا يُفهم تحويل رفض العملية كحفظ."""
    if is_editor(request):
        return JsonResponse({"saved": redirect_response.url})
    return redirect_response
