from django.urls import path

from apps.periodic_review import views

app_name = "periodic_review"

urlpatterns = [
    path("", views.review_list, name="list"),
    path("new/", views.review_create, name="create"),
    path("export/", views.review_export, name="export"),
    path("<uuid:pk>/edit/", views.review_edit, name="edit"),
]
