from django.urls import path

from apps.planning import views

app_name = "planning"

urlpatterns = [
    path("", views.plan_list, name="plan_list"),
    path("export/", views.plan_export, name="plan_export"),
    path("new/", views.plan_create, name="plan_create"),
    path("<uuid:pk>/", views.plan_detail, name="plan_detail"),
    path("<uuid:pk>/edit/", views.plan_edit, name="plan_edit"),
    path("<uuid:pk>/internal-approve/", views.plan_internal_approve, name="plan_internal_approve"),
    path("<uuid:pk>/record-decision/", views.plan_record_decision, name="plan_record_decision"),
    path("<uuid:plan_pk>/items/new/", views.item_create, name="item_create"),
    path("<uuid:plan_pk>/items/<uuid:pk>/edit/", views.item_edit, name="item_edit"),
    path("<uuid:plan_pk>/items/<uuid:pk>/delete/", views.item_delete, name="item_delete"),
]
