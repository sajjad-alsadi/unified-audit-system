from django.urls import path

from apps.tasks import views

app_name = "tasks"

urlpatterns = [
    path("", views.my_tasks, name="my_tasks"),
    path("export/", views.my_tasks_export, name="my_tasks_export"),
    path("engagements/<uuid:engagement_pk>/tasks/new/", views.task_create, name="task_create"),
    path("tasks/<uuid:pk>/edit/", views.task_edit, name="task_edit"),
    path("tasks/<uuid:pk>/cancel/", views.task_cancel, name="task_cancel"),
    path("tasks/<uuid:pk>/reopen/", views.task_reopen, name="task_reopen"),
    path("tasks/<uuid:pk>/start/", views.task_start, name="task_start"),
    path("tasks/<uuid:pk>/resume/", views.task_resume, name="task_resume"),
    path("tasks/<uuid:pk>/block/", views.task_block, name="task_block"),
    path("tasks/<uuid:pk>/done/", views.task_done, name="task_done"),
    path("bulk/start/", views.task_bulk_start, name="task_bulk_start"),
    path("bulk/assign/", views.task_bulk_assign, name="task_bulk_assign"),
]
