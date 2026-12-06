from django.urls import path

from apps.auditlog import views

app_name = "auditlog"

urlpatterns = [
    path("", views.log_list, name="list"),
    path("export/", views.log_export, name="export"),
    path("<uuid:pk>/", views.log_detail, name="detail"),
]
