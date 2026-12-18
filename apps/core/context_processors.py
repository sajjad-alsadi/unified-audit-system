from django.conf import settings


def app_version(request):
    return {"app_version": settings.APP_VERSION}


def navigation(request):
    """القائمة الجانبية المصفّاة للمستخدم؛ تُحسب كسولاً فلا تكلّف صفحات المصادقة والأخطاء استعلاماً."""
    from apps.core import navigation as nav

    def build():
        groups = nav.nav_for(getattr(request, "user", None))
        match = getattr(request, "resolver_match", None)
        app_name = getattr(match, "app_name", "") or ""
        url_name = getattr(match, "url_name", "") or ""
        for group in groups:
            group["items"] = [
                {"key": i.key, "label": i.label, "icon": i.icon, "url": nav.resolve(i), "current": nav.is_current(i, app_name, url_name)}
                for i in group["items"]
            ]
        return groups

    return {"nav_groups": build}
