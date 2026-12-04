from .models import DormSettings


def dorm_branding(request):
    try:
        settings_obj = DormSettings.get_solo()
    except Exception:
        # На случай, если миграции еще не применены
        settings_obj = None
    return {"dorm_settings": settings_obj}