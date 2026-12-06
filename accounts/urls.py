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
    path("students/import-sectors/", views.import_sectors_excel, name="import_sectors_excel"),
    path("register/", views.register_student, name="register_student"),
    path("registrations/", views.pending_registrations, name="pending_registrations"),
    path("evictions/", views.eviction_hub, name="eviction_hub"),
]