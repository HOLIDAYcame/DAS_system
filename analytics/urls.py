from django.urls import path

from . import views

urlpatterns = [
    path("", views.rating_view, name="rating_view"),
    path("export/", views.export_rating_excel, name="export_rating_excel"),
    path("charts/", views.charts_dashboard, name="charts_dashboard"),
    path(
        "annual-report/",
        views.export_annual_report_docx,
        name="export_annual_report_docx",
    ),
]
