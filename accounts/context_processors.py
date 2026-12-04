from .models import DormSettings


def dorm_branding(request):
    try:
        settings_obj = DormSettings.get_solo()
    except Exception:
        settings_obj = None

    unread_notifications = 0
    unread_messages = 0

    if getattr(request, "user", None) and request.user.is_authenticated:
        try:
            from community.models import DirectMessage, Notification
            unread_notifications = Notification.objects.filter(
                recipient=request.user, is_read=False
            ).count()
            unread_messages = DirectMessage.objects.filter(
                recipient=request.user, is_read=False
            ).count()
        except Exception:
            pass

    return {
        "dorm_settings": settings_obj,
        "unread_notifications_count": unread_notifications,
        "unread_messages_count": unread_messages,
        "total_unread_count": unread_notifications + unread_messages,
    }