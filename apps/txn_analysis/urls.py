from apps.txn_analysis import views
from django.urls import path

app_name = "txn_analysis"

urlpatterns = [
    path("rules/", views.rule_list, name="rule_list"),
    path("rules/new/", views.rule_create, name="rule_create"),
    path("rules/<uuid:pk>/approve/", views.rule_approve, name="rule_approve"),
    path("rules/<uuid:pk>/disable/", views.rule_disable, name="rule_disable"),
    path("batches/", views.batch_list, name="batch_list"),
    path("batches/import/", views.import_create, name="import_create"),
    path("batches/<uuid:pk>/", views.batch_detail, name="batch_detail"),
    path("batches/<uuid:pk>/commit/", views.batch_commit, name="batch_commit"),
    path("exemptions/<uuid:pk>/convert/", views.exemption_convert, name="exemption_convert"),
]
