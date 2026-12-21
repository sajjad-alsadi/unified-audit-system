from django.urls import path

from apps.rcm import views

app_name = "rcm"

urlpatterns = [
    path("", views.template_list, name="template_list"),
    path("new/", views.template_create, name="template_create"),
    path("versions/<uuid:pk>/", views.version_detail, name="version_detail"),
    path("versions/<uuid:pk>/edit/", views.version_edit, name="version_edit"),
    path("versions/<uuid:pk>/submit/", views.version_submit, name="version_submit"),
    path("versions/<uuid:pk>/review/", views.version_review, name="version_review"),
    path("versions/<uuid:pk>/return/", views.version_return, name="version_return"),
    path("versions/<uuid:pk>/approve/", views.version_approve, name="version_approve"),
    path("versions/<uuid:pk>/new-draft/", views.version_new_draft, name="version_new_draft"),
    path("versions/<uuid:pk>/copy/", views.copy_to_engagement, name="copy_to_engagement"),
    path("engagements/<uuid:pk>/rcm/", views.engagement_rcm, name="engagement_rcm"),
    path("engagements/<uuid:pk>/link-work-procedure/", views.link_work_procedure, name="link_work_procedure"),
    path("engagements/<uuid:pk>/link-finding/", views.link_finding, name="link_finding"),
    path("engagements/<uuid:pk>/unlink-finding/", views.unlink_finding, name="unlink_finding"),
    path("failure-report/", views.failure_report, name="failure_report"),
]
