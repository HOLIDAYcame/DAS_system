import calendar
from collections import defaultdict
from datetime import date

from django.db.models import Count, Q

from accounts.models import Room, StudentProfile

from .models import DutyEntry, StudentAbsence


def get_room_away_days_map(sector, year, month):
    """
    Возвращает словарь {room_id: set(дней месяца)}, когда в комнате нет ни одного жильца
    (все активные проживающие комнаты отметили отъезд на эту дату).
    """
    _, days_in_month = calendar.monthrange(year, month)
    month_start = date(year, month, 1)
    month_end = date(year, month, days_in_month)

    residents_by_room = defaultdict(list)
    active_residents = StudentProfile.objects.filter(
        room__sector=sector,
        is_evicted=False,
        approval_status=StudentProfile.ApprovalStatus.APPROVED,
        user__is_active=True,
    ).values_list("room_id", "id")

    resident_ids = []
    for room_id, student_id in active_residents:
        residents_by_room[room_id].append(student_id)
        resident_ids.append(student_id)

    absences_by_student = defaultdict(list)
    if resident_ids:
        absences = StudentAbsence.objects.filter(
            student_id__in=resident_ids,
            start_date__lte=month_end,
            end_date__gte=month_start,
        ).values_list("student_id", "start_date", "end_date")
        for sid, s_date, e_date in absences:
            absences_by_student[sid].append((s_date, e_date))

    away_days_map = defaultdict(set)
    for room_id, sids in residents_by_room.items():
        if not sids:
            continue
        for day in range(1, days_in_month + 1):
            current_day = date(year, month, day)
            all_away = True
            for sid in sids:
                intervals = absences_by_student.get(sid, [])
                is_absent = any(s <= current_day <= e for s, e in intervals)
                if not is_absent:
                    all_away = False
                    break
            if all_away:
                away_days_map[room_id].add(day)

    return away_days_map


def generate_monthly_schedule(sector, year, month, user=None):
    """
    Жадный алгоритм балансировки нагрузки дежурств на месяц с учётом:
    1) исторического числа дежурств каждой комнаты (кроме перегенерируемого месяца);
    2) отъездов жильцов (пропускаются комнаты, где на дату уехали все проживающие);
    3) минимального интервала отдыха (не ставить комнату 2 дня подряд).
    """
    _, days_in_month = calendar.monthrange(year, month)

    # Удаляем старый график на этот месяц до подсчёта исторической нагрузки
    DutyEntry.objects.filter(sector=sector, date__year=year, date__month=month).delete()

    rooms = list(
        Room.objects.filter(sector=sector)
        .annotate(
            past_duties=Count("duty_entries", filter=Q(duty_entries__sector=sector))
        )
        .order_by("past_duties", "number")
    )
    if not rooms:
        return {"created": 0, "skipped_away": 0}

    away_days_map = get_room_away_days_map(sector, year, month)

    # Текущая накопленная нагрузка и день последнего дежурства
    current_load = {r.id: r.past_duties for r in rooms}
    last_duty_day = {r.id: -999 for r in rooms}

    entries = []
    skipped_away_days = 0

    for day in range(1, days_in_month + 1):
        # 1. Исключаем комнаты, где на этот день все жильцы в отъезде
        available = [r for r in rooms if day not in away_days_map.get(r.id, ())]
        if len(available) < len(rooms):
            skipped_away_days += len(rooms) - len(available)

        # Резерв: если уехали вообще все комнаты крыла — берём общий список
        if not available:
            available = rooms

        # 2. Стараемся не ставить комнату два дня подряд
        rested = [r for r in available if day - last_duty_day[r.id] >= 2]
        pool = rested if rested else available

        # 3. Выбираем комнату с минимальной нагрузкой и самым давним дежурством
        chosen = min(
            pool, key=lambda r: (current_load[r.id], last_duty_day[r.id], r.number)
        )

        current_load[chosen.id] += 1
        last_duty_day[chosen.id] = day

        entries.append(
            DutyEntry(
                sector=sector,
                room=chosen,
                date=date(year, month, day),
                updated_by=user,
            )
        )

    DutyEntry.objects.bulk_create(entries)
    return {"created": len(entries), "skipped_away": skipped_away_days}
