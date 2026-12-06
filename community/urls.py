from django.urls import path
from . import views

urlpatterns = [
    path("", views.community_home, name="community_home"),
    path("event/<int:event_id>/attendance/", views.event_attendance, name="event_attendance"),
    path("info/", views.info_page, name="info_page"),
    path("budget/", views.budget_list, name="budget_list"),
    path("budget/<int:budget_id>/", views.budget_detail, name="budget_detail"),
    path("messages/", views.messages_hub, name="messages_hub"),
    path("messages/dialogs/", views.direct_messages, name="direct_messages"),
    path("messages/dialogs/<int:user_id>/", views.direct_messages, name="direct_messages_chat"),
    path("guest/", views.guest_home, name="guest_home"),
    path("media/", views.media_list, name="media_list"),
    path("events/", views.events_list, name="events_list"),
]