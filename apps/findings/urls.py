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
    path("<uuid:pk>/recommendations/new/", views.recommendation_create, name="recommendation_create"),
    path("<uuid:pk>/recommendations/<uuid:recommendation_pk>/edit/", views.recommendation_edit, name="recommendation_edit"),
    path("<uuid:pk>/recommendations/<uuid:recommendation_pk>/archive/", views.recommendation_archive, name="recommendation_archive"),
    path("<uuid:pk>/materiality/", views.finding_materiality, name="finding_materiality"),
    path("<uuid:pk>/tolerance/", views.finding_tolerance, name="finding_tolerance"),
    path("<uuid:pk>/hold/lift/", views.finding_hold_lift, name="finding_hold_lift"),
    path("<uuid:pk>/send-to-auditee/", views.finding_send_to_auditee, name="finding_send_to_auditee"),
    path("<uuid:pk>/extend-deadline/", views.finding_extend_deadline, name="finding_extend_deadline"),
]
