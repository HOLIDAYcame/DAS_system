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
    path("event/<int:event_id>/qr/", views.event_qr_panel, name="event_qr_panel"),
    path("event/<int:event_id>/qr/stats/", views.event_qr_stats, name="event_qr_stats"),
    path("event/<int:event_id>/checkin/<str:token>/", views.event_qr_checkin, name="event_qr_checkin"),
    path("event/<int:event_id>/raffle/", views.event_raffle, name="event_raffle"),
    path("rewards/", views.merch_rewards_list, name="merch_rewards_list"),
    path("work-plans/", views.work_plan_list, name="work_plan_list"),
    path("work-plans/<int:plan_id>/", views.work_plan_detail, name="work_plan_detail"),
    path("work-plans/<int:plan_id>/docx/", views.work_plan_export_docx, name="work_plan_export_docx"),
]