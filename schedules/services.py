import calendar
from datetime import date
from django.db.models import Count
from accounts.models import Room
from .models import DutyEntry


def generate_monthly_schedule(sector, year, month, user=None):
    """
    Автогенерация графика дежурств на месяц для заданного участка
    с балансировкой нагрузки по историческому количеству дежурств.
    """
    rooms = list(
        Room.objects.filter(sector=sector)
        .annotate(past_duties=Count("duty_entries"))
        .order_by("past_duties", "number")
    )

    if not rooms:
        return 0

    _, days_in_month = calendar.monthrange(year, month)

    # Удаляем старый график на этот месяц, если его перегенерируют
    DutyEntry.objects.filter(
        sector=sector, date__year=year, date__month=month
    ).delete()

    entries = []
    num_rooms = len(rooms)
    for day in range(1, days_in_month + 1):
        assigned_room = rooms[(day - 1) % num_rooms]
        entries.append(
            DutyEntry(
                sector=sector,
                room=assigned_room,
                date=date(year, month, day),
                updated_by=user,
            )
        )

    DutyEntry.objects.bulk_create(entries)
    return len(entries)