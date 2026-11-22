from django.urls import path
from . import views

urlpatterns = [
    path("", views.community_home, name="community_home"),
    path("event/<int:event_id>/attendance/", views.event_attendance, name="event_attendance"),
    path("info/", views.info_page, name="info_page"),
    path("budget/", views.budget_list, name="budget_list"),
]