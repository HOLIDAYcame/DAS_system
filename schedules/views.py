import calendar
from datetime import date
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from accounts.models import Room, Sector
from .models import DutyEntry
from .services import generate_monthly_schedule, get_room_away_days_map
from datetime import date, datetime
from .models import DutyEntry, SanitaryCheck
from django.contrib import messages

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
            res = generate_monthly_schedule(selected_sector, year, month, user=request.user)
            msg = f"График на {month:02d}.{year} сгенерирован ({res['created']} дн.)."
            if res["skipped_away"]:
                msg += f" Алгоритм учёл и обошёл {res['skipped_away']} комн.-дн. отъезда."
            messages.success(request, msg)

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

        away_days_map = get_room_away_days_map(selected_sector, year, month)

        for idx, room in enumerate(sector_rooms, start=1):
            room_away = away_days_map.get(room.id, set())
            cells = []
            for d in days:
                entry = entries_by_day.get(d)
                is_duty = bool(entry and entry.room_id == room.id)
                cells.append({
                    "day": d,
                    "is_duty": is_duty,
                    "is_completed": entry.is_completed if is_duty else False,
                    "is_away": d in room_away,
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

def _can_edit_sanitary(user):
    return user.role in {"sanitary", "elder", "chairman", "commandant"} or user.is_superuser


@login_required
def sanitary_log(request):
    today = date.today()
    sectors = Sector.objects.all()

    sector_id = request.GET.get("sector") or request.POST.get("sector")
    date_str = request.GET.get("date") or request.POST.get("date")

    try:
        selected_date = datetime.strptime(date_str, "%Y-%m-%d").date() if date_str else today
    except ValueError:
        selected_date = today

    selected_sector = None
    if sector_id:
        selected_sector = Sector.objects.filter(id=sector_id).first()
    elif hasattr(request.user, "student_profile") and request.user.student_profile.room:
        selected_sector = request.user.student_profile.room.sector
    if not selected_sector:
        selected_sector = sectors.first()

    can_edit = _can_edit_sanitary(request.user)

    if request.method == "POST" and can_edit and selected_sector:
        rooms = Room.objects.filter(sector=selected_sector)
        saved_cnt = 0
        for r in rooms:
            score_val = request.POST.get(f"score_{r.id}")
            comment_val = request.POST.get(f"comment_{r.id}", "").strip()
            if score_val and score_val.isdigit():
                score_int = max(1, min(5, int(score_val)))
                SanitaryCheck.objects.update_or_create(
                    room=r,
                    date=selected_date,
                    defaults={
                        "score": score_int,
                        "comment": comment_val,
                        "checked_by": request.user,
                    },
                )
                saved_cnt += 1
        messages.success(request, f"Обход за {selected_date:%d.%m.%Y} сохранён (оценено комнат: {saved_cnt}).")
        return redirect(f"/schedules/sanitary/?sector={selected_sector.id}&date={selected_date.isoformat()}")

    # Собираем матрицу: даты сверху (последние 10 обходов в хронологическом порядке), комнаты слева
    matrix_dates = []
    matrix_rows = []
    room_rows = []

    if selected_sector:
        rooms = list(Room.objects.filter(sector=selected_sector).order_by("number"))

        recent_dates_desc = list(
            SanitaryCheck.objects.filter(room__sector=selected_sector)
            .values_list("date", flat=True)
            .distinct()
            .order_by("-date")[:10]
        )
        matrix_dates = sorted(recent_dates_desc)

        checks_qs = SanitaryCheck.objects.filter(
            room__sector=selected_sector,
            date__in=matrix_dates,
        )
        checks_map = {(c.room_id, c.date): c for c in checks_qs}

        selected_existing = {
            c.room_id: c
            for c in SanitaryCheck.objects.filter(room__sector=selected_sector, date=selected_date)
        }

        for r in rooms:
            cells = []
            scores = []
            for d in matrix_dates:
                chk = checks_map.get((r.id, d))
                if chk:
                    scores.append(chk.score)
                cells.append({
                    "date": d,
                    "score": chk.score if chk else None,
                    "comment": chk.comment if chk else "",
                })
            avg_score = round(sum(scores) / len(scores), 1) if scores else None
            matrix_rows.append({
                "room": r,
                "cells": cells,
                "avg_score": avg_score,
            })

            sel_chk = selected_existing.get(r.id)
            room_rows.append({
                "room": r,
                "score": sel_chk.score if sel_chk else None,
                "comment": sel_chk.comment if sel_chk else "",
            })

    return render(
        request,
        "schedules/sanitary_log.html",
        {
            "sectors": sectors,
            "selected_sector": selected_sector,
            "selected_date": selected_date,
            "matrix_dates": matrix_dates,
            "matrix_rows": matrix_rows,
            "room_rows": room_rows,
            "can_edit": can_edit,
            "score_choices": [5, 4, 3, 2, 1],
        },
    )

    room_rows = []
    if selected_sector:
        rooms = Room.objects.filter(sector=selected_sector).order_by("number")
        existing = {
            c.room_id: c
            for c in SanitaryCheck.objects.filter(room__sector=selected_sector, date=selected_date)
        }
        for r in rooms:
            check = existing.get(r.id)
            room_rows.append({
                "room": r,
                "score": check.score if check else None,
                "comment": check.comment if check else "",
            })

    recent_dates = (
        SanitaryCheck.objects.filter(room__sector=selected_sector)
        .values_list("date", flat=True)
        .distinct()
        .order_by("-date")[:5]
        if selected_sector
        else []
    )

    return render(
        request,
        "schedules/sanitary_log.html",
        {
            "sectors": sectors,
            "selected_sector": selected_sector,
            "selected_date": selected_date,
            "room_rows": room_rows,
            "can_edit": can_edit,
            "recent_dates": recent_dates,
            "score_choices": [5, 4, 3, 2, 1],
        },
    )