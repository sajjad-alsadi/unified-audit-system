from django.urls import path

from apps.retention import views

app_name = "retention"

urlpatterns = [
    path("register/", views.register, name="register"),
]
