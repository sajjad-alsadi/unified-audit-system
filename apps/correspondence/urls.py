from django.urls import path

from apps.correspondence import views

app_name = "correspondence"

urlpatterns = [
    path("", views.entry_list, name="entry_list"),
    path("archive/", views.archive, name="archive"),
    path("archive/<int:year>/", views.archive_year, name="archive_year"),
    path("opening/", views.opening, name="opening"),
    path("templates/", views.template_list, name="template_list"),
    path("templates/<uuid:pk>/", views.template_detail, name="template_detail"),
    path("templates/<uuid:pk>/draft/", views.template_clone, name="template_clone"),
    path("templates/<uuid:pk>/edit/", views.template_edit, name="template_edit"),
    path("templates/<uuid:pk>/preview/", views.template_preview, name="template_preview"),
    path("templates/<uuid:pk>/activate/", views.template_activate, name="template_activate"),
    path("templates/<uuid:pk>/discard/", views.template_discard, name="template_discard"),
    path("incoming/new/", views.incoming_create, name="incoming_create"),
    path("outgoing/new/", views.ready_create, name="ready_create"),
    path("outgoing/letter/new/", views.letter_create, name="letter_create"),
    path("<uuid:pk>/", views.entry_detail, name="entry_detail"),
    path("<uuid:pk>/edit/", views.incoming_edit, name="incoming_edit"),
    path("<uuid:pk>/close/", views.incoming_close, name="incoming_close"),
    path("<uuid:pk>/reopen/", views.entry_reopen, name="entry_reopen"),
    path("<uuid:pk>/rearchive/", views.entry_rearchive, name="entry_rearchive"),
    path("<uuid:pk>/classification/", views.entry_reclassify, name="entry_reclassify"),
    path("<uuid:pk>/engagement/", views.entry_link, name="entry_link"),
    path("<uuid:pk>/letter/", views.ready_edit, name="ready_edit"),
    path("<uuid:pk>/text/", views.letter_edit, name="letter_edit"),
    path("<uuid:pk>/text/preview/", views.letter_preview, name="letter_preview"),
    path("<uuid:pk>/delete/", views.draft_delete, name="draft_delete"),
    path("<uuid:pk>/submit/", views.letter_submit, name="submit"),
    path("<uuid:pk>/review/", views.letter_review, name="review"),
    path("<uuid:pk>/return/", views.letter_return, name="return"),
    path("<uuid:pk>/approve/", views.letter_approve, name="approve"),
    path("<uuid:pk>/cancel/", views.letter_cancel, name="cancel"),
    path("<uuid:pk>/signed/", views.signed_upload, name="signed_upload"),
    path("<uuid:pk>/files/", views.file_upload, name="file_upload"),
    path("files/<uuid:pk>/download/", views.file_download, name="file_download"),
    path("files/<uuid:pk>/preview/", views.file_preview, name="file_preview"),
    path("files/<uuid:pk>/withdraw/", views.file_withdraw, name="file_withdraw"),
]
