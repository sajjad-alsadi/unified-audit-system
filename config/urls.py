from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.contrib import admin
from django.urls import include, path

handler403 = "apps.core.views.permission_denied"
handler404 = "apps.core.views.page_not_found"
handler500 = "apps.core.views.server_error"

urlpatterns = []

if settings.DEBUG:
    from django.contrib.auth.views import redirect_to_login

    def _admin_login_via_app(request, extra_context=None):
        # لوحة Django للتطوير فقط، ودخولها عبر دخول النظام بالمصادقة الثنائية لا نموذجها بكلمة المرور وحدها (م-07)
        return redirect_to_login(request.get_full_path(), "accounts:login")

    admin.site.login = _admin_login_via_app
    urlpatterns += [path("django-admin/", admin.site.urls)]

urlpatterns += i18n_patterns(
    path("", include("apps.core.urls")),
    path("", include("apps.accounts.urls")),
    path("universe/", include("apps.universe.urls")),
    path("planning/", include("apps.planning.urls")),
    path("engagements/", include("apps.engagements.urls")),
    path("correspondence/", include("apps.correspondence.urls")),
    path("tasks/", include("apps.tasks.urls")),
    path("workpapers/", include("apps.workpapers.urls")),
    path("findings/", include("apps.findings.urls")),
    path("responses/", include("apps.responses.urls")),
    path("notifications/", include("apps.notifications.urls")),
    path("reports/", include("apps.reports.urls")),
    path("periodic-review/", include("apps.periodic_review.urls")),
    path("audit-log/", include("apps.auditlog.urls")),
    path("ops/", include("apps.ops.urls")),
    path("retention/", include("apps.retention.urls")),
    path("settings/", include("apps.settings_i18n.urls")),
    path("rcm/", include("apps.rcm.urls")),
    path("sampling/", include("apps.sampling.urls")),
    path("txn/", include("apps.txn_analysis.urls")),
    prefix_default_language=False,
)

if settings.DEBUG:
    from django.conf.urls.static import static

    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATICFILES_DIRS[0])
