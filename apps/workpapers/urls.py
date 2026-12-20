from django.urls import path

from apps.workpapers import views

app_name = "workpapers"

urlpatterns = [
    path("new/<uuid:procedure_pk>/", views.workpaper_create, name="workpaper_create"),
    path("<uuid:pk>/", views.workpaper_detail, name="workpaper_detail"),
    path("<uuid:pk>/edit/", views.workpaper_edit, name="workpaper_edit"),
    path("<uuid:pk>/submit/", views.workpaper_submit, name="workpaper_submit"),
    path("<uuid:pk>/review/", views.workpaper_review, name="workpaper_review"),
    path("<uuid:pk>/return/", views.workpaper_return, name="workpaper_return"),
    path("<uuid:pk>/resume/", views.workpaper_resume, name="workpaper_resume"),
    path("<uuid:pk>/archive/", views.workpaper_archive, name="workpaper_archive"),
    path("<uuid:pk>/evidence/upload/", views.evidence_upload, name="evidence_upload"),
    path("<uuid:pk>/evidence/<uuid:evidence_pk>/download/", views.evidence_download, name="evidence_download"),
    path("<uuid:pk>/evidence/<uuid:evidence_pk>/preview/", views.evidence_preview, name="evidence_preview"),
    path("<uuid:pk>/evidence/<uuid:evidence_pk>/withdraw/", views.evidence_withdraw, name="evidence_withdraw"),
]
