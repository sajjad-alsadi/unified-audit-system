from django.urls import path

from apps.accounts import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("login/totp/", views.login_totp, name="login_totp"),
    path("login/recovery/", views.login_recovery, name="login_recovery"),
    path("logout/", views.logout_view, name="logout"),
    path("mfa/setup/", views.mfa_setup, name="mfa_setup"),
    path("mfa/recovery-codes/", views.mfa_recovery_codes, name="mfa_recovery_codes"),
    path("password/force-change/", views.force_change_password, name="force_change_password"),
    path("password/change/", views.password_change, name="password_change"),
    path("password/forgot/", views.forgot_password, name="forgot_password"),
    path("password/reset/<str:token>/", views.password_reset, name="password_reset"),
    path("policy-ack/", views.policy_ack, name="policy_ack"),
    path("profile/", views.profile, name="profile"),
    path("session/keepalive/", views.session_keepalive, name="session_keepalive"),
    path("admin/users/", views.admin_users, name="admin_users"),
    path("admin/users/new/", views.admin_user_create, name="admin_user_create"),
    path("admin/users/<uuid:user_id>/unlock/", views.admin_user_unlock, name="admin_user_unlock"),
    path("admin/users/<uuid:user_id>/mfa-reset/", views.admin_user_mfa_reset, name="admin_user_mfa_reset"),
    path("admin/users/<uuid:user_id>/force-password-change/", views.admin_user_force_password_change, name="admin_user_force_password_change"),
    path("admin/users/<uuid:user_id>/head-title/", views.admin_user_head_title, name="admin_user_head_title"),
    path("admin/users/<uuid:user_id>/deactivate/", views.admin_user_deactivate, name="admin_user_deactivate"),
    path("admin/users/<uuid:user_id>/activate/", views.admin_user_activate, name="admin_user_activate"),
    path("admin/roles/", views.admin_roles, name="admin_roles"),
    path("admin/access-requests/", views.admin_access_requests, name="admin_access_requests"),
    path("admin/access-requests/<uuid:request_id>/decide/", views.admin_access_request_decide, name="admin_access_request_decide"),
    path("admin/access-requests/<uuid:request_id>/execute/", views.admin_access_request_execute, name="admin_access_request_execute"),
]
