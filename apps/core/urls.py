from django.urls import path

from apps.core import views

app_name = "core"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("design/", views.design_gallery, name="design_gallery"),
    path("search/", views.global_search, name="search"),
]
