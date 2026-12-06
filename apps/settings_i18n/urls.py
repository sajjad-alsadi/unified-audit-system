from django.urls import path

from apps.settings_i18n import views

app_name = "app_settings"

urlpatterns = [
    path("", views.settings_page, name="page"),
    path("holidays/new/", views.holiday_create, name="holiday_create"),
    path("holidays/<int:pk>/delete/", views.holiday_delete, name="holiday_delete"),
]
