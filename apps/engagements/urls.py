from django.urls import path

from apps.engagements import views

app_name = "engagements"

urlpatterns = [
    path("", views.engagement_list, name="engagement_list"),
    path("new/", views.engagement_create, name="engagement_create"),
    path("<uuid:pk>/", views.engagement_detail, name="engagement_detail"),
    path("<uuid:pk>/bundle/", views.engagement_bundle, name="engagement_bundle"),
    path("<uuid:pk>/edit/", views.engagement_edit, name="engagement_edit"),
    path("<uuid:pk>/members/assign/", views.member_assign, name="member_assign"),
    path("<uuid:pk>/members/<uuid:member_pk>/remove/", views.member_remove, name="member_remove"),
    path("<uuid:pk>/declarations/sign/", views.declaration_sign, name="declaration_sign"),
    path("<uuid:pk>/start/", views.engagement_start, name="engagement_start"),
    path("<uuid:pk>/under-review/", views.engagement_under_review, name="engagement_under_review"),
    path("<uuid:pk>/reopen/", views.engagement_reopen, name="engagement_reopen"),
    path("<uuid:pk>/to-reporting/", views.engagement_to_reporting, name="engagement_to_reporting"),
    path("<uuid:pk>/complete/", views.engagement_complete, name="engagement_complete"),
    path("<uuid:pk>/cancel/", views.engagement_cancel, name="engagement_cancel"),
    path("<uuid:pk>/program/", views.work_program_manage, name="work_program"),
    path("<uuid:pk>/program/create/", views.work_program_create, name="work_program_create"),
    path("<uuid:pk>/program/procedures/add/", views.procedure_add, name="procedure_add"),
    path("<uuid:pk>/program/procedures/<uuid:procedure_pk>/edit/", views.procedure_edit, name="procedure_edit"),
    path("<uuid:pk>/program/procedures/<uuid:procedure_pk>/remove/", views.procedure_remove, name="procedure_remove"),
    path("<uuid:pk>/program/approve/", views.work_program_approve, name="work_program_approve"),
]
