from django.urls import path

from apps.responses import views

app_name = "responses"

urlpatterns = [
    path("my/", views.my_findings, name="my_findings"),
    path(
        "finding/<uuid:finding_pk>/auditee/",
        views.auditee_finding_detail,
        name="auditee_finding_detail",
    ),
    path("finding/<uuid:finding_pk>/respond/", views.response_create, name="response_create"),
    path("<uuid:pk>/", views.response_detail, name="response_detail"),
    path("<uuid:pk>/review/", views.response_review, name="response_review"),
    path("<uuid:pk>/cancel/", views.response_cancel, name="response_cancel"),
    path("<uuid:response_pk>/attachments/upload/", views.attachment_upload, name="attachment_upload"),
    path("attachments/<uuid:pk>/", views.attachment_download, name="attachment_download"),
    path("attachments/<uuid:pk>/preview/", views.attachment_preview, name="attachment_preview"),
    path("attachments/<uuid:pk>/delete/", views.attachment_delete, name="attachment_delete"),
    path(
        "finding/<uuid:finding_pk>/window/open/",
        views.response_window_open,
        name="response_window_open",
    ),
]
