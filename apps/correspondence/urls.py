from django.urls import path

from apps.correspondence import views

app_name = "correspondence"

urlpatterns = [
    path("", views.entry_list, name="entry_list"),
    path("opening/", views.opening, name="opening"),
    path("incoming/new/", views.incoming_create, name="incoming_create"),
    path("<uuid:pk>/", views.entry_detail, name="entry_detail"),
    path("<uuid:pk>/edit/", views.incoming_edit, name="incoming_edit"),
    path("<uuid:pk>/close/", views.incoming_close, name="incoming_close"),
    path("<uuid:pk>/reopen/", views.entry_reopen, name="entry_reopen"),
    path("<uuid:pk>/classification/", views.entry_reclassify, name="entry_reclassify"),
    path("<uuid:pk>/engagement/", views.entry_link, name="entry_link"),
    path("<uuid:pk>/files/", views.file_upload, name="file_upload"),
    path("files/<uuid:pk>/download/", views.file_download, name="file_download"),
    path("files/<uuid:pk>/preview/", views.file_preview, name="file_preview"),
    path("files/<uuid:pk>/withdraw/", views.file_withdraw, name="file_withdraw"),
]
