from django.conf import settings
from django.utils.functional import SimpleLazyObject


def app_version(request):
    return {"app_version": settings.APP_VERSION}


def navigation(request):
    """حالة التنقل للمستخدم؛ تُحسب كسولاً فلا تكلّف صفحات المصادقة والأخطاء استعلاماً."""
    from apps.core import navigation as nav

    def build():
        groups = nav.nav_for(getattr(request, "user", None))
        match = getattr(request, "resolver_match", None)
        app_name = getattr(match, "app_name", "") or ""
        url_name = getattr(request, "nav_url_name", None) or getattr(match, "url_name", "") or ""
        primary, more = nav.mobile_split(groups)
        more_keys = {i.key for i in more}

        def view(item):
            return {
                "key": item.key,
                "label": item.label,
                "icon": item.icon,
                "url": nav.resolve(item),
                "current": nav.is_current(item, app_name, url_name),
                "bucket": "more" if item.key in more_keys else "primary",
            }

        shaped = [{"key": g["key"], "label": g["label"], "items": [view(i) for i in g["items"]]} for g in groups]
        more_items = [i for g in shaped for i in g["items"] if i["bucket"] == "more"]
        current = [i for g in shaped for i in g["items"] if i["current"]]
        return {
            "groups": shaped,
            "more": more_items,
            "more_current": any(i["current"] for i in more_items),
            "current_label": current[0]["label"] if current else "",
            "current_key": current[0]["key"] if current else "",
        }

    return {"nav_state": SimpleLazyObject(build)}
