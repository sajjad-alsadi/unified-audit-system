from django.urls import path

from apps.responses import views

app_name = "responses"

urlpatterns = [
    path("finding/<uuid:finding_pk>/respond/", views.response_create, name="response_create"),
    path("<uuid:pk>/review/", views.response_review, name="response_review"),
]
