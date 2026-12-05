from django.urls import path

from apps.findings import views

app_name = "findings"

urlpatterns = [
    path("new/<uuid:engagement_pk>/", views.finding_create, name="finding_create"),
    path("<uuid:pk>/", views.finding_detail, name="finding_detail"),
    path("<uuid:pk>/edit/", views.finding_edit, name="finding_edit"),
    path("<uuid:pk>/submit/", views.finding_submit, name="finding_submit"),
    path("<uuid:pk>/approve/", views.finding_approve, name="finding_approve"),
    path("<uuid:pk>/return/", views.finding_return, name="finding_return"),
    path("<uuid:pk>/archive/", views.finding_archive, name="finding_archive"),
]
