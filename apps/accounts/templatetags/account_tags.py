from django import template
from django.urls import translate_url
from django.utils.translation import gettext

register = template.Library()


@register.simple_tag
def has_permission(user, code):
    try:
        return user.has_permission(code)
    except AttributeError:
        return False


@register.simple_tag
def nav_label(app_name, url_name=""):
    if app_name == "accounts":
        return gettext("الملف الشخصي") if url_name == "profile" else gettext("الإدارة")
    labels = {
        "core": "لوحة المؤشرات",
        "universe": "عالم التدقيق",
        "planning": "الخطة السنوية",
        "engagements": "مهام التدقيق",
        "tasks": "مهامي",
        "findings": "متابعة الملاحظات",
        "periodic_review": "الأعمال الرقابية الدورية",
        "auditlog": "سجل التدقيق",
        "app_settings": "الإعدادات",
        "responses": "ملاحظات جهتي",
        "notifications": "التنبيهات",
        "retention": "سجل الاحتفاظ",
    }
    return gettext(labels[app_name]) if app_name in labels else ""


@register.simple_tag(takes_context=True)
def switch_language(context, lang_code):
    request = context.get("request")
    if request is None:
        return "/"
    return translate_url(request.get_full_path(), lang_code)
