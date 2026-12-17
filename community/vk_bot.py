import json
import logging
import os
import random
import tempfile
import urllib.parse
import urllib.request
from datetime import date

from django.conf import settings
from django.core.cache.backends.filebased import FileBasedCache

from accounts.models import DormSettings, GuestVisit, StudentProfile, User
from community.models import Event, EventAttendance
from maintenance.models import RepairRequest
from schedules.models import DutyEntry

logger = logging.getLogger(__name__)

# Файловый кэш для шагов диалога и защиты от дублей Callback API (без миграций БД)
_bot_cache = FileBasedCache(os.path.join(tempfile.gettempdir(), "das_vk_bot_cache"), {})

REPAIR_CATS = {
    "сантехника": RepairRequest.Category.PLUMBING,
    "электрика": RepairRequest.Category.ELECTRICITY,
    "мебель": RepairRequest.Category.FURNITURE,
    "прочее": RepairRequest.Category.OTHER,
}


def _btn(label, color="secondary"):
    return {"action": {"type": "text", "label": label}, "color": color}


def build_keyboard(user=None):
    is_staff = bool(
        user
        and (
            user.role in {"chairman", "commandant", "elder", "secretary"}
            or user.is_superuser
        )
    )
    if is_staff:
        last_btn = _btn("Сводка дня", "primary")
    else:
        enabled = True if not user else getattr(user, "notify_vk_enabled", True)
        last_btn = _btn("Уведомления: ВКЛ" if enabled else "Уведомления: ВЫКЛ", "secondary")

    kb = {
        "one_time": False,
        "buttons": [
            [_btn("Ближайшее дежурство", "primary"), _btn("Мои справки", "secondary")],
            [_btn("Мероприятия", "positive"), _btn("Карта активности", "secondary")],
            [_btn("Заявка на ремонт", "negative"), last_btn],
        ],
    }
    return json.dumps(kb, ensure_ascii=False)


def build_repair_keyboard():
    kb = {
        "one_time": True,
        "buttons": [
            [_btn("Сантехника", "primary"), _btn("Электрика", "primary")],
            [_btn("Мебель", "secondary"), _btn("Прочее", "secondary")],
            [_btn("Отмена", "negative")],
        ],
    }
    return json.dumps(kb, ensure_ascii=False)


def send_vk_reply(peer_id, text, user=None, keyboard=None):
    """Отправка ответа через api.vk.com (работает на бесплатном PythonAnywhere)."""
    token = getattr(settings, "VK_BOT_TOKEN", "")
    if not token or not peer_id:
        return False

    payload = {
        "peer_id": int(peer_id),
        "random_id": random.randint(1, 2_147_483_647),
        "message": text[:4000],
        "keyboard": keyboard if keyboard is not None else build_keyboard(user),
        "access_token": token,
        "v": "5.199",
    }
    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(
        "https://api.vk.com/method/messages.send",
        data=data,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            if "error" in result:
                logger.error("VK API error: %s", result["error"])
                return False
            return True
    except Exception:
        logger.exception("Failed to send VK message to peer_id=%s", peer_id)
        return False


def is_duplicate_event(event_id):
    """Защита от повторной доставки одного и того же события от ВК."""
    if not event_id:
        return False
    key = f"vk_ev_{event_id}"
    if _bot_cache.get(key):
        return True
    _bot_cache.set(key, 1, timeout=300)
    return False


def handle_vk_message(vk_uid, peer_id, text):
    """Единая точка обработки входящего сообщения от пользователя ВК."""
    text = (text or "").strip()
    low = text.lower()
    state_key = f"vk_repair_{vk_uid}"

    # 1. Привязка аккаунта по коду
    if low.startswith("привязать") or low.startswith("das-"):
        parts = text.split()
        code = parts[-1].upper() if parts else ""
        user = User.objects.filter(vk_link_code__iexact=code).exclude(vk_link_code="").first()
        if not user:
            send_vk_reply(
                peer_id,
                "Код не найден или устарел. Сгенерируйте новый код в разделе «Мой профиль» на сайте.",
            )
            return
        User.objects.filter(vk_id=vk_uid).exclude(id=user.id).update(vk_id=None)
        user.vk_id = vk_uid
        user.vk_link_code = ""
        user.save(update_fields=["vk_id", "vk_link_code"])
        send_vk_reply(
            peer_id,
            f"Готово! Аккаунт «{user.full_name}» ({user.get_role_display()}) привязан.\n"
            "Пользуйтесь кнопками ниже!",
            user=user,
        )
        return

    user = User.objects.select_related("student_profile__room").filter(vk_id=vk_uid).first()
    if not user:
        send_vk_reply(
            peer_id,
            "Привет! Я бот системы общежития ДАС.\n"
            "Чтобы привязать аккаунт:\n"
            "1. Откройте «Мой профиль» на сайте.\n"
            "2. Нажмите «Получить код привязки ВК».\n"
            "3. Отправьте мне: привязать ВАШ_КОД",
        )
        return

    profile = getattr(user, "student_profile", None)

    # 2. Обработка диалога «Заявка на ремонт»
    st = _bot_cache.get(state_key)
    if st:
        if low == "отмена":
            _bot_cache.delete(state_key)
            send_vk_reply(peer_id, "Подача заявки на ремонт отменена.", user=user)
            return

        if st["step"] == "cat":
            cat_code = REPAIR_CATS.get(low)
            if not cat_code:
                send_vk_reply(
                    peer_id,
                    "Выберите категорию кнопкой ниже (или нажмите «Отмена»):",
                    user=user,
                    keyboard=build_repair_keyboard(),
                )
                return
            _bot_cache.set(state_key, {"step": "desc", "category": cat_code}, timeout=600)
            send_vk_reply(
                peer_id,
                "Опишите проблему одним сообщением (например: «Течёт кран в раковине»):",
                user=user,
            )
            return

        if st["step"] == "desc":
            req = RepairRequest.objects.create(
                author=user,
                room=profile.room if profile else None,
                category=st["category"],
                description=text,
            )
            _bot_cache.delete(state_key)
            room_txt = f"комн. {req.room.number}" if req.room else "комната не указана"
            send_vk_reply(
                peer_id,
                f"✅ Заявка на ремонт №{req.id} принята!\n"
                f"• Категория: {req.get_category_display()}\n"
                f"• {room_txt}\n"
                f"• Описание: {req.description}",
                user=user,
            )
            return

    # 3. Старт подачи заявки на ремонт
    if "ремонт" in low:
        _bot_cache.set(state_key, {"step": "cat"}, timeout=600)
        send_vk_reply(
            peer_id,
            "Выберите категорию поломки:",
            user=user,
            keyboard=build_repair_keyboard(),
        )
        return

    # 4. Переключение уведомлений
    if "уведомлен" in low:
        user.notify_vk_enabled = not user.notify_vk_enabled
        user.save(update_fields=["notify_vk_enabled"])
        status_txt = (
            "ВКЛЮЧЕНЫ"
            if user.notify_vk_enabled
            else "ОТКЛЮЧЕНЫ (кроме вызовов в студсовет)"
        )
        send_vk_reply(peer_id, f"Рассылки в ВК теперь {status_txt}.", user=user)
        return

    # 5. Ближайшее дежурство
    if "дежурств" in low:
        if not profile or not profile.room:
            send_vk_reply(peer_id, "К вашему аккаунту не привязана комната.", user=user)
        else:
            duty = (
                DutyEntry.objects.select_related("sector")
                .filter(room=profile.room, date__gte=date.today())
                .order_by("date")
                .first()
            )
            if duty:
                send_vk_reply(
                    peer_id,
                    f"Ближайшее дежурство комнаты {profile.room.number}:\n"
                    f"📅 {duty.date.strftime('%d.%m.%Y')} ({duty.sector.name})",
                    user=user,
                )
            else:
                send_vk_reply(
                    peer_id,
                    f"В текущем графике дежурств комнаты {profile.room.number} пока нет.",
                    user=user,
                )
        return

    # 6. Мои справки и пропуск
    if "справк" in low or "флюор" in low or "пропуск" in low:
        if not profile:
            send_vk_reply(peer_id, "Карточка проживающего не привязана к аккаунту.", user=user)
        else:
            fluro = (
                f"до {profile.fluorography_until.strftime('%d.%m.%Y')}"
                if profile.fluorography_until
                else "нет данных"
            )
            med = profile.med_086_date.strftime("%d.%m.%Y") if profile.med_086_date else "нет данных"
            pass_date = getattr(profile, "effective_pass_valid_until", None)
            pass_until = pass_date.strftime("%d.%m.%Y") if pass_date else "не указан"
            send_vk_reply(
                peer_id,
                f"Статус документов ({user.full_name}):\n"
                f"• Комната: {profile.room.number if profile.room else 'не назначена'}\n"
                f"• Пропуск действует до: {pass_until}\n"
                f"• Флюорография: {fluro}\n"
                f"• Справка 086/у: {med}\n"
                f"• Оплачено: {profile.payment_amount} ₽",
                user=user,
            )
        return

    # 7. Карта активности
    if "карта" in low or "активн" in low:
        if not profile:
            send_vk_reply(peer_id, "Карточка проживающего не привязана к аккаунту.", user=user)
        else:
            cfg = DormSettings.get_solo()
            goal = (
                getattr(cfg, "merch_milestone_step", None)
                or getattr(cfg, "activity_card_goal", 5)
                or 5
            )
            total = EventAttendance.objects.filter(student=profile).count()
            progress = total % goal
            left = goal - progress
            filled = "🟢" * progress + "⚪" * left
            send_vk_reply(
                peer_id,
                f"Ваша карта активности ДАС:\n{filled} ({progress}/{goal})\n"
                f"Всего посещено мероприятий: {total}.\n"
                f"До следующей раздатки осталось: {left} мер.",
                user=user,
            )
        return

    # 8. Мероприятия
    if "мероприят" in low:
        events = Event.objects.filter(date__gte=date.today()).order_by("date")[:5]
        if not events:
            send_vk_reply(peer_id, "Предстоящих мероприятий пока нет.", user=user)
        else:
            lines = ["🎉 Ближайшие мероприятия ДАС:"]
            for ev in events:
                loc = f" · {ev.location}" if getattr(ev, "location", "") else ""
                desc = (ev.description or "").strip()
                if len(desc) > 160:
                    desc = desc[:157] + "..."
                entry = f"\n📅 {ev.date.strftime('%d.%m.%Y')} — {ev.title}{loc}"
                if desc:
                    entry += f"\n{desc}"
                lines.append(entry)
            send_vk_reply(peer_id, "\n".join(lines), user=user)
        return

    # 9. Сводка дня (для руководства и старост)
    if "сводк" in low and (
        user.role in {"chairman", "commandant", "elder", "secretary"} or user.is_superuser
    ):
        today = date.today()
        duties_today = DutyEntry.objects.select_related("room", "sector").filter(date=today)
        duty_lines = [
            f"• {d.sector.name}: комн. {d.room.number}" for d in duties_today
        ] or ["• Дежурств на сегодня нет"]
        new_repairs = RepairRequest.objects.filter(status=RepairRequest.Status.NEW).count()
        pending_regs = StudentProfile.objects.filter(
            approval_status=StudentProfile.ApprovalStatus.PENDING
        ).count()
        guests_today = GuestVisit.objects.filter(
            visit_date=today, status=GuestVisit.Status.APPROVED
        ).count()
        send_vk_reply(
            peer_id,
            f"📊 Сводка ДАС на {today.strftime('%d.%m.%Y')}:\n"
            f"• Новых заявок на ремонт: {new_repairs}\n"
            f"• Заявок на заселение: {pending_regs}\n"
            f"• Одобренных гостей сегодня: {guests_today}\n\n"
            f"Дежурные комнаты сегодня:\n" + "\n".join(duty_lines),
            user=user,
        )
        return

    # 10. Помощь по умолчанию
    send_vk_reply(
        peer_id,
        f"Вы авторизованы как {user.full_name} ({user.get_role_display()}).\n"
        "Используйте кнопки меню ниже (или напишите «уведомления», чтобы вкл/выкл рассылку).",
        user=user,
    )