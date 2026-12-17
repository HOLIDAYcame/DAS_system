from django.urls import path

from . import views

urlpatterns = [
    path("", views.schedule_list, name="schedule_list"),
    path("sanitary/", views.sanitary_log, name="sanitary_log"),
]
