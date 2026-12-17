from django.urls import path

from community import views as community_views

from . import views

urlpatterns = [
    path("", views.community_home, name="community_home"),
    path(
        "event/<int:event_id>/attendance/",
        views.event_attendance,
        name="event_attendance",
    ),
    path("info/", views.info_page, name="info_page"),
    path("budget/", views.budget_list, name="budget_list"),
    path("budget/<int:budget_id>/", views.budget_detail, name="budget_detail"),
    path("messages/", views.messages_hub, name="messages_hub"),
    path("messages/dialogs/", views.direct_messages, name="direct_messages"),
    path(
        "messages/dialogs/<int:user_id>/",
        views.direct_messages,
        name="direct_messages_chat",
    ),
    path("guest/", views.guest_home, name="guest_home"),
    path("media/", views.media_list, name="media_list"),
    path("events/", views.events_list, name="events_list"),
    path("event/<int:event_id>/qr/", views.event_qr_panel, name="event_qr_panel"),
    path("event/<int:event_id>/qr/stats/", views.event_qr_stats, name="event_qr_stats"),
    path(
        "event/<int:event_id>/checkin/<str:token>/",
        views.event_qr_checkin,
        name="event_qr_checkin",
    ),
    path("event/<int:event_id>/raffle/", views.event_raffle, name="event_raffle"),
    path("rewards/", views.merch_rewards_list, name="merch_rewards_list"),
    path("work-plans/", views.work_plan_list, name="work_plan_list"),
    path("work-plans/<int:plan_id>/", views.work_plan_detail, name="work_plan_detail"),
    path(
        "work-plans/<int:plan_id>/docx/",
        views.work_plan_export_docx,
        name="work_plan_export_docx",
    ),
    path("ovk/", views.ovk_hub, name="ovk_hub"),
    path("ovk/manage/", views.ovk_manage, name="ovk_manage"),
    path("ovk/manage/<int:conf_id>/", views.ovk_manage, name="ovk_manage_detail"),
    path(
        "ovk/<int:conf_id>/protocol/", views.ovk_protocol_docx, name="ovk_protocol_docx"
    ),
    path("pravovukha/", views.pravovukha_hub, name="pravovukha_hub"),
    path("pravovukha/answer/", views.daily_quiz_answer, name="daily_quiz_answer"),
    path("polls/", views.polls_manage, name="polls_manage"),
    path(
        "polls/<int:poll_id>/vote/",
        views.dashboard_poll_vote,
        name="dashboard_poll_vote",
    ),
    path("council/", views.council_manage, name="council_manage"),
    path(
        "council/attendance-sheet/",
        views.council_attendance_sheet,
        name="council_attendance_sheet",
    ),
    path(
        "council/attendance-sheet/docx/",
        views.council_attendance_sheet_docx,
        name="council_attendance_sheet_docx",
    ),
    path("media/<int:post_id>/edit/", views.media_edit, name="media_edit"),
    path("event/<int:event_id>/edit/", views.event_edit, name="event_edit"),
    path("manifest.json", community_views.pwa_manifest, name="pwa_manifest"),
    path("sw.js", community_views.pwa_service_worker, name="pwa_service_worker"),
    path("initiatives/", views.initiatives_hub, name="initiatives_hub"),
    path("board/", views.board_list, name="board_list"),
    path("vk-callback/", views.vk_callback, name="vk_callback"),
]
