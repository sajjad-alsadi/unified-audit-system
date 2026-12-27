from django.urls import path

from apps.reports import views

app_name = "reports"

urlpatterns = [
    path("", views.report_list, name="list"),
    path("new/", views.report_create, name="report_create"),
    path("<uuid:pk>/", views.report_detail, name="report_detail"),
    path("<uuid:pk>/details/", views.report_details_edit, name="report_details_edit"),
    path("<uuid:pk>/submit-review/", views.report_submit_review, name="report_submit_review"),
    path("<uuid:pk>/review/", views.report_review, name="report_review"),
    path("<uuid:pk>/return-draft/", views.report_return_draft, name="report_return_draft"),
    path("<uuid:pk>/approve/", views.report_approve, name="report_approve"),
    path("<uuid:pk>/issue/", views.report_issue, name="report_issue"),
    path("<uuid:pk>/correct/", views.report_correct, name="report_correct"),
    path("corrections/<uuid:pk>/approve/", views.correction_approve, name="correction_approve"),
    path("corrections/<uuid:pk>/reject/", views.correction_reject, name="correction_reject"),
    path("corrections/<uuid:pk>/withdraw/", views.correction_withdraw, name="correction_withdraw"),
    path("corrections/<uuid:pk>/preview/", views.correction_preview, name="correction_preview"),
    path("<uuid:pk>/annual-opinion/", views.annual_opinion_write, name="annual_opinion_write"),
    path("<uuid:pk>/annual-opinion/approve/", views.annual_opinion_approve, name="annual_opinion_approve"),
    path("<uuid:pk>/pdf/", views.report_pdf, name="report_pdf"),
    path("<uuid:pk>/distribute/", views.report_distribute, name="report_distribute"),
    path("distributions/<uuid:pk>/password/", views.distribution_password, name="distribution_password"),
    path("distributions/<uuid:pk>/download/", views.distribution_download, name="distribution_download"),
    path("role-exchange/", views.role_exchange, name="role_exchange"),
    path("texts/", views.text_list, name="text_list"),
    path("import/", views.import_dashboard, name="import_dashboard"),
    path("import/upload/", views.import_upload, name="import_upload"),
    path("import/<uuid:pk>/", views.import_batch, name="import_batch"),
    path("import/<uuid:pk>/commit/", views.import_commit, name="import_commit"),
    path("import/<uuid:pk>/reject/", views.import_reject, name="import_reject"),
    path("texts/new/", views.text_create, name="text_create"),
    path("kpis/", views.kpi_dashboard, name="kpi_dashboard"),
    path("kpis/export/", views.kpi_export, name="kpi_export"),
    path("management-pack/", views.management_pack, name="management_pack"),
    path("management-pack/generate/", views.management_pack_generate, name="management_pack_generate"),
]
