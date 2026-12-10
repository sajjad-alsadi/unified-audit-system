from django.urls import path

from apps.universe import views

app_name = "universe"

urlpatterns = [
    path("", views.entity_list, name="entity_list"),
    path("export/", views.entity_export, name="entity_export"),
    path("new/", views.entity_create, name="entity_create"),
    path("<uuid:pk>/", views.entity_detail, name="entity_detail"),
    path("<uuid:pk>/edit/", views.entity_edit, name="entity_edit"),
    path("<uuid:pk>/toggle-active/", views.entity_toggle_active, name="entity_toggle_active"),
    path("<uuid:pk>/delete/", views.entity_delete, name="entity_delete"),
    path("<uuid:entity_pk>/assessments/new/", views.assessment_create, name="assessment_create"),
    path(
        "<uuid:entity_pk>/assessments/<uuid:assessment_pk>/approve/",
        views.assessment_approve,
        name="assessment_approve",
    ),
]
