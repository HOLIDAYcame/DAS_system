from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("students/", views.student_database, name="student_database"),
    path("students/export/", views.export_students_excel, name="export_students_excel"),
    path(
        "login/",
        auth_views.LoginView.as_view(template_name="accounts/login.html"),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("acts/", views.acts_list, name="acts_list"),
    path("acts/<int:act_id>/print/", views.act_print, name="act_print"),
    path("students/import/", views.import_students_excel, name="import_students_excel"),
    path(
        "students/import-sectors/",
        views.import_sectors_excel,
        name="import_sectors_excel",
    ),
    path("register/", views.register_student, name="register_student"),
    path("registrations/", views.pending_registrations, name="pending_registrations"),
    path("evictions/", views.eviction_hub, name="eviction_hub"),
    path("profile/", views.user_profile, name="user_profile"),
    path(
        "students/<int:profile_id>/doc/<str:doc_field>/",
        views.student_document_view,
        name="student_document_view",
    ),
    path(
        "password-reset/",
        auth_views.PasswordResetView.as_view(
            template_name="accounts/password_reset_form.html"
        ),
        name="password_reset",
    ),
    path(
        "password-reset/done/",
        auth_views.PasswordResetDoneView.as_view(
            template_name="accounts/password_reset_done.html"
        ),
        name="password_reset_done",
    ),
    path(
        "reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="accounts/password_reset_confirm.html"
        ),
        name="password_reset_confirm",
    ),
    path(
        "reset/done/",
        auth_views.PasswordResetCompleteView.as_view(
            template_name="accounts/password_reset_complete.html"
        ),
        name="password_reset_complete",
    ),
    path("students/<int:profile_id>/edit/", views.student_edit, name="student_edit"),
    path(
        "students/import-wizard/",
        views.import_students_wizard,
        name="import_students_wizard",
    ),
    path(
        "students/import-template/",
        views.download_import_template,
        name="download_import_template",
    ),
    path("rooms/", views.rooms_chessboard, name="rooms_chessboard"),
    path("audit-log/", views.audit_log_view, name="audit_log"),
    path("backup/download/", views.download_db_backup, name="download_db_backup"),
    path("transfers/", views.transfer_list, name="transfer_list"),
    path(
        "students/<int:profile_id>/pass/", views.student_qr_pass, name="student_qr_pass"
    ),
    path("guests/", views.guest_log, name="guest_log"),
    path("my-pass/", views.my_digital_pass, name="my_digital_pass"),
    path(
        "guests/<int:visit_id>/pass/<str:token>/",
        views.guest_qr_pass,
        name="guest_qr_pass",
    ),
    path(
        "profile-changes/",
        views.profile_changes_moderation,
        name="profile_changes_moderation",
    ),
    path(
        "profile-changes/<int:req_id>/file/",
        views.pending_change_file_view,
        name="pending_change_file_view",
    ),
    path("watchman/", views.watchman_dashboard, name="watchman_dashboard"),
    path(
        "register/check-username/",
        views.check_username_available,
        name="check_username_available",
    ),
    path("manager/", views.manager_dashboard, name="manager_dashboard"),
]
