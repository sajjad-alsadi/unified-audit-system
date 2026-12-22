"""عرض نموذج النافذة بنفس تحقق الصفحة وصلاحياتها."""
from django.contrib import messages
from django.http import HttpResponse, JsonResponse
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


def rejected(request, message, redirect_response):
    """خطأ لا يخص حقلاً (ملف مرفوض مثلاً): يظهر داخل النافذة وتبقى القيم والملف المختار."""
    if is_editor(request):
        return JsonResponse({"error": str(message)})
    messages.error(request, message)
    return redirect_response


class EditorRedirectMiddleware:
    """تحويل الخادم داخل طلب نافذة يصير انتقالاً فعلياً، فلا يستهلك الطلب الوسيط رسالة المستخدم.

    مثال: قفل الحساب من نافذة تغيير كلمة المرور يُنهي الجلسة ويحوّل إلى الدخول برسالة السبب.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if is_editor(request) and response.status_code in (301, 302, 303):
            redirect_response, response = response, HttpResponse()
            response["HX-Redirect"] = redirect_response.url
            response.cookies = redirect_response.cookies
        return response
