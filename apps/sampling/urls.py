from apps.sampling import views
from django.urls import path

app_name = "sampling"

urlpatterns = [
    path("", views.run_list, name="run_list"),
    path("new/<uuid:engagement_pk>/", views.run_create, name="run_create"),
    path("runs/<uuid:pk>/", views.run_detail, name="run_detail"),
    path("runs/<uuid:pk>/reproduce/", views.run_reproduce, name="run_reproduce"),
]
