from datetime import date, timedelta

from django.utils import timezone

from accounts.models import StudentProfile
from schedules.models import DutyEntry

from .models import Event, Notification


def run_automated_reminders(actor=None):
    """
    Проверяет базу и рассылает автоматические уведомления студентам:
    1) Флюорография истекает в ближайшие 14 дней или уже просрочена.
    2) Завтра дежурство комнаты по графику.
    3) Не зафиксирована оплата за проживание.
    Возвращает словарь со счётчиками отправленных уведомлений.
    """
    today = date.today()
    tomorrow = today + timedelta(days=1)
    soon_limit = today + timedelta(days=14)
    week_ago = timezone.now() - timedelta(days=7)

    # Чтобы не спамить: собираем уже отправленные за последние 7 дней (user_id, title)
    recent_sent = set(
        Notification.objects.filter(created_at__gte=week_ago).values_list(
            "recipient_id", "title"
        )
    )

    def send_once(user, category, title, message):
        key = (user.id, title)
        if key in recent_sent:
            return False
        Notification.objects.create(
            recipient=user,
            sender=actor,
            category=category,
            title=title,
            message=message,
        )
        from .gateway import send_external_notification

        send_external_notification(user, title, message, category=category)
        recent_sent.add(key)
        return True

    stats = {"fluro": 0, "duty": 0, "payment": 0, "events": 0}

    active_students = StudentProfile.objects.select_related("user", "room").filter(
        is_evicted=False,
        approval_status=StudentProfile.ApprovalStatus.APPROVED,
        user__is_active=True,
    )

    # 1. Флюорография и оплата
    for sp in active_students:
        if sp.fluorography_until:
            if sp.fluorography_until < today:
                title = "Просрочена флюорография"
                msg = (
                    f"Срок действия вашей флюорографии истёк {sp.fluorography_until.strftime('%d.%m.%Y')}. "
                    "Пожалуйста, пройдите обследование и принесите справку коменданту."
                )
                if send_once(sp.user, Notification.Category.WARNING, title, msg):
                    stats["fluro"] += 1
            elif sp.fluorography_until <= soon_limit:
                days_left = (sp.fluorography_until - today).days
                title = "Скоро истекает флюорография"
                msg = (
                    f"Срок вашей флюорографии истекает через {days_left} дн. "
                    f"({sp.fluorography_until.strftime('%d.%m.%Y')}). Заранее обновите справку."
                )
                if send_once(sp.user, Notification.Category.WARNING, title, msg):
                    stats["fluro"] += 1

        if (sp.payment_amount or 0) <= 0:
            title = "Напоминание об оплате общежития"
            msg = (
                "В базе общежития не зафиксирована ваша оплата за проживание. "
                "Если вы уже оплатили — занесите чек коменданту или секретарю."
            )
            if send_once(sp.user, Notification.Category.INFO, title, msg):
                stats["payment"] += 1

    # 2. Дежурство комнаты завтра
    tomorrow_duties = DutyEntry.objects.select_related("room", "sector").filter(
        date=tomorrow,
        is_completed=False,
    )
    for duty in tomorrow_duties:
        room_students = active_students.filter(room=duty.room)
        title = f"Завтра дежурство комнаты {duty.room.number} ({tomorrow.strftime('%d.%m')})"
        msg = (
            f"Напоминаем: завтра ({tomorrow.strftime('%d.%m.%Y')}) ваша комната {duty.room.number} "
            f"дежурит по графику участка «{duty.sector.name}». Если не можете — заранее найдите замену."
        )
        for sp in room_students:
            if send_once(sp.user, Notification.Category.INFO, title, msg):
                stats["duty"] += 1

    # 3. Напоминания о ближайших мероприятиях (завтра и сегодня)
    upcoming_events = Event.objects.filter(date__in=[today, tomorrow])
    # 3. Напоминания о ближайших мероприятиях (завтра и сегодня)
    upcoming_events = Event.objects.filter(date__in=[today, tomorrow])
    for ev in upcoming_events:
        when_label = "Сегодня" if ev.date == today else "Завтра"
        loc = f"\n📍 Место: {ev.location}" if getattr(ev, "location", "") else ""
        desc = (ev.description or "").strip()
        if len(desc) > 400:
            desc = desc[:397] + "..."
        desc_block = f"\n\n{desc}" if desc else ""

        title = f"{when_label} мероприятие: {ev.title}"
        msg = (
            f"📅 {when_label} ({ev.date.strftime('%d.%m.%Y')}) пройдёт «{ev.title}»."
            f"{loc}{desc_block}"
        )
        for sp in active_students:
            if send_once(sp.user, Notification.Category.EVENT, title, msg):
                stats["events"] += 1

    stats["total"] = stats["fluro"] + stats["duty"] + stats["payment"] + stats["events"]

    stats["total"] = stats["fluro"] + stats["duty"] + stats["payment"]
    return stats
