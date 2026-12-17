import json
import random
import urllib.parse
import urllib.request

from django.conf import settings

CATEGORY_PREFIX = {
    "summon": "🚨 [ВЫЗОВ В СТУДСОВЕТ]",
    "warning": "⚠️ [ВАЖНО]",
    "event": "🎉 [МЕРОПРИЯТИЕ]",
    "info": "ℹ️ [ДАС СИСТЕМА]",
}


def send_vk_message(vk_user_id, text):
    """Отправка личного сообщения пользователю от имени сообщества ВК."""
    token = getattr(settings, "VK_BOT_TOKEN", "")
    if not token or not vk_user_id:
        return False

    params = urllib.parse.urlencode(
        {
            "user_id": int(vk_user_id),
            "random_id": random.randint(1, 2_147_483_647),
            "message": text[:4000],
            "access_token": token,
            "v": "5.199",
        }
    ).encode("utf-8")

    try:
        req = urllib.request.Request(
            "https://api.vk.com/method/messages.send",
            data=params,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return "response" in data
    except Exception:
        return False


def send_external_notification(user, title, message, category="info", force=False):
    """
    Единая точка отправки внешних уведомлений (VK; в будущем MAX / Telegram).
    Вызов в студсовет (summon) и force=True приходят всегда; остальные — по настройке пользователя.
    """
    is_critical = force or category == "summon"
    if not is_critical and not getattr(user, "notify_vk_enabled", True):
        return False

    prefix = CATEGORY_PREFIX.get(category, "ℹ️ [ДАС СИСТЕМА]")
    full_text = f"{prefix}\n{title}\n\n{message}"

    sent_any = False
    if getattr(user, "vk_id", None) and send_vk_message(user.vk_id, full_text):
        sent_any = True

    return sent_any
