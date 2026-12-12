from collections import defaultdict
from django.contrib import messages
from django.db.models import Count
from django.shortcuts import redirect, render
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import render
import openpyxl
from accounts.models import Sector
from .services import calculate_activity_rating


@login_required
def rating_view(request):
    if not request.user.can_view_activity_score and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ к рейтингу активности закрыт для студентов.")

    sector_id = request.GET.get("sector")
    sector_id = int(sector_id) if sector_id and sector_id.isdigit() else None

    rating_rows, dorm_stats = calculate_activity_rating(sector_id=sector_id)
    sectors = Sector.objects.all()

    return render(
        request,
        "analytics/rating.html",
        {
            "rating_rows": rating_rows,
            "dorm_stats": dorm_stats,
            "sectors": sectors,
            "selected_sector_id": sector_id,
        },
    )


@login_required
def export_rating_excel(request):
    if not request.user.can_view_activity_score and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ запрещен.")

    sector_id = request.GET.get("sector")
    sector_id = int(sector_id) if sector_id and sector_id.isdigit() else None
    rating_rows, _ = calculate_activity_rating(sector_id=sector_id)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Аттестация"

    ws.append([
        "Место", "ФИО", "Комната", "Группа",
        "Дежурства (раз)", "Баллы за дежурства",
        "Мероприятия (раз)", "Баллы за мероприятия",
        "Сан. дни (раз)", "Баллы за сан. дни",
        "Акты (шт)", "Штраф", "ИТОГ",
    ])

    for idx, row in enumerate(rating_rows, start=1):
        s = row["student"]
        ws.append([
            idx,
            s.user.full_name,
            s.room.number if s.room else "",
            s.group_number,
            row["duties_cnt"],
            row["duties_pts"],
            row["events_cnt"],
            row["events_pts"],
            row["sanitary_cnt"],
            row["sanitary_pts"],
            row["acts_cnt"],
            row["penalty_pts"],
            row["total_score"],
        ])

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = 'attachment; filename="attestation_rating.xlsx"'
    wb.save(response)
    return response

@login_required
def charts_dashboard(request):
    """Аналитический дашборд с графиками (Chart.js) и кнопкой запуска автонапоминаний."""
    if not request.user.can_view_activity_score and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ к аналитике закрыт для студентов.")

    can_run_reminders = request.user.role in {"commandant", "chairman", "secretary"} or request.user.is_superuser

    if request.method == "POST" and request.POST.get("action") == "run_reminders" and can_run_reminders:
        from community.services import run_automated_reminders
        res = run_automated_reminders(actor=request.user)
        messages.success(
            request,
            f"Проверка завершена! Отправлено новых напоминаний: {res['total']} "
            f"(флюорография: {res['fluro']}, дежурства на завтра: {res['duty']}, оплата: {res['payment']}).",
        )
        return redirect("charts_dashboard")

    from accounts.models import Room, StudentProfile
    from accounts.services import get_active_residents_by_room
    from community.models import EventAttendance
    from maintenance.models import RepairRequest

    # 1. Активность и акты по участкам (из существующего скоринга)
    _, dorm_stats = calculate_activity_rating()
    sector_cmp = dorm_stats.get("sector_comparison", [])
    sector_labels = [s["sector"].name for s in sector_cmp]
    sector_activity = [float(s["activity_pct"]) for s in sector_cmp]
    sector_acts = [int(s["acts_cnt"]) for s in sector_cmp]

    # 2. Посещаемость мероприятий по месяцам (последние 8 месяцев с данными)
    month_counts = defaultdict(int)
    for att in EventAttendance.objects.select_related("event").all():
        ym = att.event.date.strftime("%Y-%m")
        month_counts[ym] += 1
    sorted_months = sorted(month_counts.items())[-8:]
    month_labels = [m for m, _ in sorted_months]
    month_values = [v for _, v in sorted_months]

    # 3. Заявки на ремонт по статусам и категориям
    status_labels_map = dict(RepairRequest.Status.choices)
    status_counts = dict(
        RepairRequest.objects.values_list("status").annotate(cnt=Count("id"))
    )
    repair_status_labels = [label for code, label in RepairRequest.Status.choices]
    repair_status_values = [status_counts.get(code, 0) for code, _ in RepairRequest.Status.choices]

    cat_counts = dict(
        RepairRequest.objects.values_list("category").annotate(cnt=Count("id"))
    )
    repair_cat_labels = [label for code, label in RepairRequest.Category.choices]
    repair_cat_values = [cat_counts.get(code, 0) for code, _ in RepairRequest.Category.choices]

    # 4. Заполненность комнат по этажам
    residents_map = get_active_residents_by_room()
    floor_occ = defaultdict(int)
    floor_free = defaultdict(int)
    for room in Room.objects.all():
        occ = len(residents_map.get(room.id, []))
        floor_occ[room.floor] += occ
        floor_free[room.floor] += max(0, room.capacity - occ)

    floors_sorted = sorted(set(floor_occ.keys()) | set(floor_free.keys()))
    floor_labels = [f"{f} этаж" for f in floors_sorted]
    floor_occ_values = [floor_occ[f] for f in floors_sorted]
    floor_free_values = [floor_free[f] for f in floors_sorted]

    charts_data = {
        "sector_labels": sector_labels,
        "sector_activity": sector_activity,
        "sector_acts": sector_acts,
        "month_labels": month_labels,
        "month_values": month_values,
        "repair_status_labels": repair_status_labels,
        "repair_status_values": repair_status_values,
        "repair_cat_labels": repair_cat_labels,
        "repair_cat_values": repair_cat_values,
        "floor_labels": floor_labels,
        "floor_occ_values": floor_occ_values,
        "floor_free_values": floor_free_values,
    }

    return render(
        request,
        "analytics/charts.html",
        {
            "charts_data": charts_data,
            "dorm_stats": dorm_stats,
            "can_run_reminders": can_run_reminders,
            "repairs_total": sum(repair_status_values),
            "repairs_done": status_counts.get(RepairRequest.Status.DONE, 0),
        },
    )