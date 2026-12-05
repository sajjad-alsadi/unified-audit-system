from django.urls import path

from apps.responses import views

app_name = "responses"

urlpatterns = [
    path("finding/<uuid:finding_pk>/respond/", views.response_create, name="response_create"),
    path("<uuid:pk>/", views.response_detail, name="response_detail"),
    path("<uuid:pk>/review/", views.response_review, name="response_review"),
    path("<uuid:response_pk>/attachments/upload/", views.attachment_upload, name="attachment_upload"),
    path("attachments/<uuid:pk>/delete/", views.attachment_delete, name="attachment_delete"),
]
