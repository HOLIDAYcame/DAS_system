import random
from datetime import date

import vk_api
from django.conf import settings
from django.core.management.base import BaseCommand
from vk_api.bot_longpoll import VkBotEventType, VkBotLongPoll
from vk_api.keyboard import VkKeyboard, VkKeyboardColor

from accounts.models import DormSettings, GuestVisit, StudentProfile, User
from community.models import Event, EventAttendance
from maintenance.models import RepairRequest
from schedules.models import DutyEntry

REPAIR_CATS = {
    "сантехника": RepairRequest.Category.PLUMBING,
    "электрика": RepairRequest.Category.ELECTRICITY,
    "мебель": RepairRequest.Category.FURNITURE,
    "прочее": RepairRequest.Category.OTHER,
}


def build_keyboard(user=None):
    kb = VkKeyboard(one_time=False)
    kb.add_button("Ближайшее дежурство", color=VkKeyboardColor.PRIMARY)
    kb.add_button("Мои справки", color=VkKeyboardColor.SECONDARY)
    kb.add_line()
    kb.add_button("Мероприятия", color=VkKeyboardColor.POSITIVE)
    kb.add_button("Карта активности", color=VkKeyboardColor.SECONDARY)
    kb.add_line()
    kb.add_button("Заявка на ремонт", color=VkKeyboardColor.NEGATIVE)
    if user and (
        user.role in {"chairman", "commandant", "elder", "secretary"}
        or user.is_superuser
    ):
        kb.add_button("Сводка дня", color=VkKeyboardColor.PRIMARY)
    else:
        toggle_lbl = (
            "Уведомления: ВКЛ"
            if (not user or user.notify_vk_enabled)
            else "Уведомления: ВЫКЛ"
        )
        kb.add_button(toggle_lbl, color=VkKeyboardColor.SECONDARY)
    return kb.get_keyboard()


def build_repair_keyboard():
    kb = VkKeyboard(one_time=True)
    kb.add_button("Сантехника", color=VkKeyboardColor.PRIMARY)
    kb.add_button("Электрика", color=VkKeyboardColor.PRIMARY)
    kb.add_line()
    kb.add_button("Мебель", color=VkKeyboardColor.SECONDARY)
    kb.add_button("Прочее", color=VkKeyboardColor.SECONDARY)
    kb.add_line()
    kb.add_button("Отмена", color=VkKeyboardColor.NEGATIVE)
    return kb.get_keyboard()


class Command(BaseCommand):
    help = "Запускает интерактивного бота сообщества ВКонтакте (ДАС)."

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

        # Состояние диалога подачи заявки на ремонт: {vk_uid: {"step": "cat"|"desc", "category": str}}
        repair_state = {}

        def reply(peer_id, text, user=None, kb=None):
            vk.messages.send(
                peer_id=peer_id,
                random_id=random.randint(1, 2_147_483_647),
                message=text,
                keyboard=kb if kb is not None else build_keyboard(user),
            )

        self.stdout.write(
            self.style.SUCCESS(
                "VK-бот ДАС (расширенная версия) запущен! Ожидание сообщений..."
            )
        )

        for event in longpoll.listen():
            if event.type != VkBotEventType.MESSAGE_NEW or not event.from_user:
                continue

            msg = event.obj.message
            vk_uid = msg["from_id"]
            peer_id = msg["peer_id"]
            text = (msg.get("text") or "").strip()
            low = text.lower()

            # 1. Привязка аккаунта по коду
            if low.startswith(("привязать", "das-")):
                parts = text.split()
                code = parts[-1].upper() if parts else ""
                user = (
                    User.objects.filter(vk_link_code__iexact=code)
                    .exclude(vk_link_code="")
                    .first()
                )
                if not user:
                    reply(
                        peer_id,
                        "Код не найден или устарел. Сгенерируйте новый код в разделе «Мой профиль» на сайте.",
                    )
                    continue
                User.objects.filter(vk_id=vk_uid).exclude(id=user.id).update(vk_id=None)
                user.vk_id = vk_uid
                user.vk_link_code = ""
                user.save(update_fields=["vk_id", "vk_link_code"])
                reply(
                    peer_id,
                    f"Готово! Аккаунт «{user.full_name}» ({user.get_role_display()}) привязан.\n"
                    "Пользуйтесь кнопками ниже!",
                    user=user,
                )
                continue

            user = (
                User.objects.select_related("student_profile__room")
                .filter(vk_id=vk_uid)
                .first()
            )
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

            # 2. Обработка диалога «Заявка на ремонт»
            if vk_uid in repair_state:
                if low == "отмена":
                    repair_state.pop(vk_uid, None)
                    reply(peer_id, "Подача заявки на ремонт отменена.", user=user)
                    continue

                st = repair_state[vk_uid]
                if st["step"] == "cat":
                    cat_code = REPAIR_CATS.get(low)
                    if not cat_code:
                        reply(
                            peer_id,
                            "Выберите категорию кнопкой ниже (или нажмите «Отмена»):",
                            user=user,
                            kb=build_repair_keyboard(),
                        )
                        continue
                    repair_state[vk_uid] = {"step": "desc", "category": cat_code}
                    reply(
                        peer_id,
                        "Опишите проблему одним сообщением (например: «Течёт кран в раковине»):",
                        user=user,
                    )
                    continue

                if st["step"] == "desc":
                    req = RepairRequest.objects.create(
                        author=user,
                        room=profile.room if profile else None,
                        category=st["category"],
                        description=text,
                    )
                    repair_state.pop(vk_uid, None)
                    room_txt = (
                        f"комн. {req.room.number}" if req.room else "комната не указана"
                    )
                    reply(
                        peer_id,
                        f"✅ Заявка на ремонт №{req.id} принята!\n"
                        f"• Категория: {req.get_category_display()}\n"
                        f"• {room_txt}\n"
                        f"• Описание: {req.description}",
                        user=user,
                    )
                    continue

            # 3. Старт подачи заявки на ремонт
            if "ремонт" in low:
                repair_state[vk_uid] = {"step": "cat"}
                reply(
                    peer_id,
                    "Выберите категорию поломки:",
                    user=user,
                    kb=build_repair_keyboard(),
                )
                continue

            # 4. Переключение уведомлений
            if "уведомлен" in low:
                user.notify_vk_enabled = not user.notify_vk_enabled
                user.save(update_fields=["notify_vk_enabled"])
                status_txt = (
                    "ВКЛЮЧЕНЫ"
                    if user.notify_vk_enabled
                    else "ОТКЛЮЧЕНЫ (кроме вызовов в студсовет)"
                )
                reply(peer_id, f"Рассылки в ВК теперь {status_txt}.", user=user)
                continue

            # 5. Ближайшее дежурство
            if "дежурств" in low:
                if not profile or not profile.room:
                    reply(peer_id, "К вашему аккаунту не привязана комната.", user=user)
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
                            user=user,
                        )
                    else:
                        reply(
                            peer_id,
                            f"В текущем графике дежурств комнаты {profile.room.number} пока нет.",
                            user=user,
                        )
                continue

            # 6. Мои справки и пропуск
            if "справк" in low or "флюор" in low or "пропуск" in low:
                if not profile:
                    reply(
                        peer_id,
                        "Карточка проживающего не привязана к аккаунту.",
                        user=user,
                    )
                else:
                    fluro = (
                        f"до {profile.fluorography_until.strftime('%d.%m.%Y')}"
                        if profile.fluorography_until
                        else "нет данных"
                    )
                    med = (
                        profile.med_086_date.strftime("%d.%m.%Y")
                        if profile.med_086_date
                        else "нет данных"
                    )
                    pass_until = profile.effective_pass_valid_until.strftime("%d.%m.%Y")
                    reply(
                        peer_id,
                        f"Статус документов ({user.full_name}):\n"
                        f"• Комната: {profile.room.number if profile.room else 'не назначена'}\n"
                        f"• Пропуск действует до: {pass_until}\n"
                        f"• Флюорография: {fluro}\n"
                        f"• Справка 086/у: {med}\n"
                        f"• Оплачено: {profile.payment_amount} ₽",
                        user=user,
                    )
                continue

            # 7. Карта активности (прогресс до раздатки)
            if "карта" in low or "активн" in low:
                if not profile:
                    reply(
                        peer_id,
                        "Карточка проживающего не привязана к аккаунту.",
                        user=user,
                    )
                else:
                    cfg = DormSettings.get_solo()
                    goal = getattr(cfg, "activity_card_goal", 5) or 5
                    total = EventAttendance.objects.filter(student=profile).count()
                    progress = total % goal
                    left = goal - progress
                    filled = "🟢" * progress + "⚪" * left
                    reply(
                        peer_id,
                        f"Ваша карта активности ДАС:\n{filled} ({progress}/{goal})\n"
                        f"Всего посещено мероприятий: {total}.\n"
                        f"До следующей раздатки осталось: {left} мер.",
                        user=user,
                    )
                continue

            # 8. Мероприятия
            elif "мероприят" in low:
                events = Event.objects.filter(date__gte=date.today()).order_by("date")[
                    :5
                ]
                if not events:
                    reply(peer_id, "Предстоящих мероприятий пока нет.")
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
                    reply(peer_id, "\n".join(lines))

            # 9. Сводка дня (для руководства и старост)
            if "сводк" in low and (
                user.role in {"chairman", "commandant", "elder", "secretary"}
                or user.is_superuser
            ):
                today = date.today()
                duties_today = DutyEntry.objects.select_related(
                    "room", "sector"
                ).filter(date=today)
                duty_lines = [
                    f"• {d.sector.name}: комн. {d.room.number}" for d in duties_today
                ] or ["• Дежурств на сегодня нет"]
                new_repairs = RepairRequest.objects.filter(
                    status=RepairRequest.Status.NEW
                ).count()
                pending_regs = StudentProfile.objects.filter(
                    approval_status=StudentProfile.ApprovalStatus.PENDING
                ).count()
                guests_today = GuestVisit.objects.filter(
                    visit_date=today, status=GuestVisit.Status.APPROVED
                ).count()
                reply(
                    peer_id,
                    f"📊 Сводка ДАС на {today.strftime('%d.%m.%Y')}:\n"
                    f"• Новых заявок на ремонт: {new_repairs}\n"
                    f"• Заявок на заселение: {pending_regs}\n"
                    f"• Одобренных гостей сегодня: {guests_today}\n\n"
                    f"Дежурные комнаты сегодня:\n" + "\n".join(duty_lines),
                    user=user,
                )
                continue

            # 10. Помощь по умолчанию
            reply(
                peer_id,
                f"Вы авторизованы как {user.full_name} ({user.get_role_display()}).\n"
                "Используйте кнопки меню ниже (или напишите «уведомления», чтобы вкл/выкл рассылку).",
                user=user,
            )
