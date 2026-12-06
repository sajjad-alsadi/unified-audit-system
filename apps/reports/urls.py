from django.urls import path

from apps.reports import views

app_name = "reports"

urlpatterns = [
    path("", views.report_list, name="list"),
    path("kpis/", views.kpi_dashboard, name="kpi_dashboard"),
]
