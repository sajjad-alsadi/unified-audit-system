from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.contrib import admin
from django.urls import include, path

urlpatterns = []

if settings.DEBUG:
    urlpatterns += [path("django-admin/", admin.site.urls)]

urlpatterns += i18n_patterns(
    path("", include("apps.core.urls")),
    path("", include("apps.accounts.urls")),
    path("universe/", include("apps.universe.urls")),
    path("planning/", include("apps.planning.urls")),
    path("engagements/", include("apps.engagements.urls")),
    path("tasks/", include("apps.tasks.urls")),
    path("workpapers/", include("apps.workpapers.urls")),
    path("findings/", include("apps.findings.urls")),
    path("responses/", include("apps.responses.urls")),
    path("notifications/", include("apps.notifications.urls")),
    path("reports/", include("apps.reports.urls")),
    path("periodic-review/", include("apps.periodic_review.urls")),
    path("audit-log/", include("apps.auditlog.urls")),
    path("settings/", include("apps.settings_i18n.urls")),
    prefix_default_language=False,
)

if settings.DEBUG:
    from django.conf.urls.static import static

    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATICFILES_DIRS[0])
