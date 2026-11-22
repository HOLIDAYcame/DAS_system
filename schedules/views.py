import calendar
from datetime import date
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from accounts.models import Room, Sector
from .models import DutyEntry
from .services import generate_monthly_schedule


def _can_edit_schedule(user, sector=None):
    if user.is_superuser or user.role in {"commandant", "chairman"}:
        return True
    if user.role == "elder" and sector and sector.elder_id == user.id:
        return True
    return False


@login_required
def schedule_list(request):
    today = date.today()
    sectors = Sector.objects.select_related("elder").all()

    sector_id = request.GET.get("sector") or request.POST.get("sector")
    year = int(request.GET.get("year") or request.POST.get("year") or today.year)
    month = int(request.GET.get("month") or request.POST.get("month") or today.month)

    selected_sector = None
    if sector_id:
        selected_sector = Sector.objects.select_related("elder").filter(id=sector_id).first()
    elif hasattr(request.user, "student_profile") and request.user.student_profile.room:
        selected_sector = request.user.student_profile.room.sector
    if not selected_sector:
        selected_sector = sectors.first()

    can_edit = _can_edit_schedule(request.user, selected_sector)

    if request.method == "POST" and selected_sector and can_edit:
        action = request.POST.get("action")

        if action == "generate":
            generate_monthly_schedule(selected_sector, year, month, user=request.user)

        elif action == "toggle_cell":
            room_id = int(request.POST.get("room_id"))
            day = int(request.POST.get("day"))
            target_date = date(year, month, day)
            room = Room.objects.filter(id=room_id, sector=selected_sector).first()

            if room:
                entry = DutyEntry.objects.filter(sector=selected_sector, date=target_date).first()
                if entry and entry.room_id == room.id:
                    # Если кликнули по уже назначенной ячейке — переключаем статус "Выполнено"
                    entry.is_completed = not entry.is_completed
                    entry.updated_by = request.user
                    entry.save()
                else:
                    # Иначе назначаем эту комнату на выбранный день
                    DutyEntry.objects.update_or_create(
                        sector=selected_sector,
                        date=target_date,
                        defaults={"room": room, "is_completed": False, "updated_by": request.user},
                    )

        return redirect(f"/schedules/?sector={selected_sector.id}&year={year}&month={month}")

    _, days_in_month = calendar.monthrange(year, month)
    days = list(range(1, days_in_month + 1))

    matrix_rows = []
    if selected_sector:
        sector_rooms = Room.objects.filter(sector=selected_sector).order_by("number")
        entries = DutyEntry.objects.filter(
            sector=selected_sector, date__year=year, date__month=month
        )
        entries_by_day = {e.date.day: e for e in entries}

        for idx, room in enumerate(sector_rooms, start=1):
            cells = []
            for d in days:
                entry = entries_by_day.get(d)
                is_duty = bool(entry and entry.room_id == room.id)
                cells.append({
                    "day": d,
                    "is_duty": is_duty,
                    "is_completed": entry.is_completed if is_duty else False,
                })
            matrix_rows.append({"index": idx, "room": room, "cells": cells})

    months = [
        (1, "Январь"), (2, "Февраль"), (3, "Март"), (4, "Апрель"),
        (5, "Май"), (6, "Июнь"), (7, "Июль"), (8, "Август"),
        (9, "Сентябрь"), (10, "Октябрь"), (11, "Ноябрь"), (12, "Декабрь"),
    ]
    month_name = dict(months).get(month, "").upper()

    return render(
        request,
        "schedules/schedule_list.html",
        {
            "sectors": sectors,
            "selected_sector": selected_sector,
            "year": year,
            "month": month,
            "month_name": month_name,
            "months": months,
            "days": days,
            "matrix_rows": matrix_rows,
            "can_edit": can_edit,
        },
    )