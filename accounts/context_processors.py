from .models import DormSettings


def dorm_branding(request):
    try:
        settings_obj = DormSettings.get_solo()
    except Exception:
        settings_obj = None

    unread_notifications = 0
    unread_messages = 0
    pending_reg_count = 0
    pending_moderation_count = 0
    can_moderate_profile_changes = False
    ovk_is_visible = False

    if getattr(request, "user", None) and request.user.is_authenticated:
        try:
            from community.models import DirectMessage, ElectionConference, Notification

            ovk_is_visible = ElectionConference.objects.filter(is_visible=True).exists()

            unread_notifications = Notification.objects.filter(
                recipient=request.user, is_read=False
            ).count()
            unread_messages = DirectMessage.objects.filter(
                recipient=request.user, is_read=False
            ).count()
            from .models import ProfileChangeRequest, StudentProfile

            can_moderate_profile_changes = (
                request.user.role
                in {"commandant", "chairman", "secretary"}
                or request.user.is_superuser
            )
            if can_moderate_profile_changes:
                pending_moderation_count = ProfileChangeRequest.objects.filter(
                    status=ProfileChangeRequest.Status.PENDING
                ).count()
            if request.user.role != "student" or request.user.is_superuser:
                pending_reg_count = StudentProfile.objects.filter(
                    approval_status=StudentProfile.ApprovalStatus.PENDING
                ).count()
        except Exception:
            pass

    return {
        "dorm_settings": settings_obj,
        "unread_notifications_count": unread_notifications,
        "unread_messages_count": unread_messages,
        "total_unread_count": unread_notifications + unread_messages,
        "pending_reg_count": pending_reg_count,
        "pending_moderation_count": pending_moderation_count,
        "can_moderate_profile_changes": can_moderate_profile_changes,
        "ovk_is_visible": ovk_is_visible,
    }
