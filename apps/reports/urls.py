from django.urls import path

from apps.reports import views

app_name = "reports"

urlpatterns = [
    path("", views.report_list, name="list"),
    path("new/", views.report_create, name="report_create"),
    path("<uuid:pk>/", views.report_detail, name="report_detail"),
    path("<uuid:pk>/submit-review/", views.report_submit_review, name="report_submit_review"),
    path("<uuid:pk>/return-draft/", views.report_return_draft, name="report_return_draft"),
    path("<uuid:pk>/approve/", views.report_approve, name="report_approve"),
    path("<uuid:pk>/issue/", views.report_issue, name="report_issue"),
    path("<uuid:pk>/correct/", views.report_correct, name="report_correct"),
    path("<uuid:pk>/pdf/", views.report_pdf, name="report_pdf"),
    path("<uuid:pk>/distribute/", views.report_distribute, name="report_distribute"),
    path("distributions/<uuid:pk>/password/", views.distribution_password, name="distribution_password"),
    path("distributions/<uuid:pk>/download/", views.distribution_download, name="distribution_download"),
    path("role-exchange/", views.role_exchange, name="role_exchange"),
    path("texts/", views.text_list, name="text_list"),
    path("texts/new/", views.text_create, name="text_create"),
    path("kpis/", views.kpi_dashboard, name="kpi_dashboard"),
]
