from django.urls import path

from apps.periodic_review import advance_report, advances, views

app_name = "periodic_review"

urlpatterns = [
    path("finance/legacy/", views.financial, {"section": "legacy"}, name="legacy"),
    path("finance/legacy/export/", views.financial_export, {"section": "legacy"}, name="legacy_export"),
    path("finance/transactions/", views.financial, {"section": "transactions"}, name="transactions"),
    path("finance/transactions/export/", views.financial_export, {"section": "transactions"}, name="transactions_export"),
    path("finance/entries/", views.financial, {"section": "entries"}, name="entries"),
    path("finance/entries/export/", views.financial_export, {"section": "entries"}, name="entries_export"),
    path("inbox/", advances.inbox, name="inbox"),
    path("notes/<uuid:pk>/<slug:action>/", advances.note_action, name="note_action"),
    path("advances/export/", advance_report.export, name="advance_export"),
    path("advances/", advance_report.index, name="advances"),
    path("advances/new/", advances.create, name="advance_create"),
    path("advances/<uuid:pk>/", advances.detail, name="advance"),
    path("advances/<uuid:pk>/<slug:action>/", advances.action, name="advance_action"),
    path("", views.review_list, name="list"),
    path("new/", views.review_create, name="create"),
    path("export/", views.review_export, name="export"),
    path("<uuid:pk>/edit/", views.review_edit, name="edit"),
]
