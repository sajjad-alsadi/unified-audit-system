from django.urls import path

from apps.retention import views

app_name = "retention"

urlpatterns = [
    path("register/", views.register, name="register"),
    path("requests/", views.requests_list, name="requests"),
    path("requests/create/<str:engagement_number>/", views.request_create, name="request_create"),
    path("requests/<int:pk>/approve/", views.request_approve, name="request_approve"),
    path("requests/<int:pk>/reject/", views.request_reject, name="request_reject"),
    path("requests/<int:pk>/execute/", views.request_execute, name="request_execute"),
    path("records/", views.records_list, name="records"),
]
