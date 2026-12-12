from datetime import date
import random
from django.conf import settings
from django.core.management.base import BaseCommand
import vk_api
from vk_api.bot_longpoll import VkBotEventType, VkBotLongPoll
from vk_api.keyboard import VkKeyboard, VkKeyboardColor

from accounts.models import User
from community.models import Event
from schedules.models import DutyEntry


def build_keyboard():
    kb = VkKeyboard(one_time=False)
    kb.add_button("Ближайшее дежурство", color=VkKeyboardColor.PRIMARY)
    kb.add_button("Мои справки", color=VkKeyboardColor.SECONDARY)
    kb.add_line()
    kb.add_button("Мероприятия", color=VkKeyboardColor.POSITIVE)
    kb.add_button("Помощь", color=VkKeyboardColor.SECONDARY)
    return kb.get_keyboard()


class Command(BaseCommand):
    help = "Запускает бота сообщества ВКонтакте (привязка аккаунтов + команды студентов)."

    def handle(self, *args, **options):
        token = getattr(settings, "VK_BOT_TOKEN", "")
        group_id = getattr(settings, "VK_GROUP_ID", "")

        if not token or not group_id:
            self.stderr.write(
                self.style.ERROR("Укажите VK_BOT_TOKEN и VK_GROUP_ID в файле .env!")
            )
            return

        vk_session = vk_api.VkApi(token=token)
        vk = vk_session.get_api()
        longpoll = VkBotLongPoll(vk_session, int(group_id))
        keyboard = build_keyboard()

        def reply(peer_id, text):
            vk.messages.send(
                peer_id=peer_id,
                random_id=random.randint(1, 2_147_483_647),
                message=text,
                keyboard=keyboard,
            )

        self.stdout.write(self.style.SUCCESS("VK-бот ДАС успешно запущен! Ожидание сообщений..."))

        for event in longpoll.listen():
            if event.type != VkBotEventType.MESSAGE_NEW or not event.from_user:
                continue

            msg = event.obj.message
            vk_uid = msg["from_id"]
            peer_id = msg["peer_id"]
            text = (msg.get("text") or "").strip()
            low = text.lower()

            # 1. Привязка аккаунта: "привязать DAS-1A2B3C" или просто "DAS-1A2B3C"
            if low.startswith("привязать") or low.startswith("das-"):
                parts = text.split()
                code = parts[-1].upper() if parts else ""
                user = User.objects.filter(vk_link_code__iexact=code).exclude(vk_link_code="").first()
                if not user:
                    reply(peer_id, "Код не найден или устарел. Сгенерируйте новый код в разделе «Мой профиль» на сайте.")
                    continue
                # Снимаем старую привязку, если этот VK ID был на другом аккаунте
                User.objects.filter(vk_id=vk_uid).exclude(id=user.id).update(vk_id=None)
                user.vk_id = vk_uid
                user.vk_link_code = ""
                user.save(update_fields=["vk_id", "vk_link_code"])
                reply(
                    peer_id,
                    f"Готово! Аккаунт «{user.full_name}» ({user.get_role_display()}) успешно привязан.\n"
                    "Теперь сюда будут приходить уведомления из системы ДАС.",
                )
                continue

            # Проверяем, привязан ли пользователь
            user = User.objects.select_related("student_profile__room").filter(vk_id=vk_uid).first()
            if not user:
                reply(
                    peer_id,
                    "Привет! Я бот системы общежития ДАС.\n"
                    "Чтобы привязать аккаунт:\n"
                    "1. Откройте «Мой профиль» на сайте.\n"
                    "2. Нажмите «Получить код привязки ВК».\n"
                    "3. Отправьте мне: привязать ВАШ_КОД",
                )
                continue

            profile = getattr(user, "student_profile", None)

            # 2. Ближайшее дежурство
            if "дежурств" in low:
                if not profile or not profile.room:
                    reply(peer_id, "К вашему аккаунту не привязана комната.")
                else:
                    duty = (
                        DutyEntry.objects.select_related("sector")
                        .filter(room=profile.room, date__gte=date.today())
                        .order_by("date")
                        .first()
                    )
                    if duty:
                        reply(
                            peer_id,
                            f"Ближайшее дежурство комнаты {profile.room.number}:\n"
                            f"📅 {duty.date.strftime('%d.%m.%Y')} ({duty.sector.name})",
                        )
                    else:
                        reply(peer_id, f"В текущем графике дежурств комнаты {profile.room.number} пока нет.")

            # 3. Мои справки и оплата
            elif "справк" in low or "флюор" in low:
                if not profile:
                    reply(peer_id, "Карточка проживающего не привязана к аккаунту.")
                else:
                    fluro = (
                        f"до {profile.fluorography_until.strftime('%d.%m.%Y')}"
                        if profile.fluorography_until
                        else "нет данных"
                    )
                    med = profile.med_086_date.strftime("%d.%m.%Y") if profile.med_086_date else "нет данных"
                    reply(
                        peer_id,
                        f"Статус документов ({user.full_name}):\n"
                        f"• Комната: {profile.room.number if profile.room else 'не назначена'}\n"
                        f"• Флюорография: {fluro}\n"
                        f"• Справка 086/у: {med}\n"
                        f"• Оплачено: {profile.payment_amount} ₽",
                    )

            # 4. Ближайшие мероприятия
            elif "мероприят" in low:
                events = Event.objects.filter(date__gte=date.today()).order_by("date")[:5]
                if not events:
                    reply(peer_id, "Предстоящих мероприятий пока нет.")
                else:
                    lines = ["Ближайшие мероприятия ДАС:"]
                    for ev in events:
                        loc = f" · {ev.location}" if getattr(ev, "location", "") else ""
                        lines.append(f"• {ev.date.strftime('%d.%m.%Y')} — {ev.title}{loc}")
                    reply(peer_id, "\n".join(lines))

            # 5. Помощь
            else:
                reply(
                    peer_id,
                    f"Вы авторизованы как {user.full_name}.\n"
                    "Используйте кнопки ниже:\n"
                    "• Ближайшее дежурство\n"
                    "• Мои справки\n"
                    "• Мероприятия",
                )