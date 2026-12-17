from collections import defaultdict

import openpyxl
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render

from accounts.models import Sector
from community.models import Event

from .services import calculate_activity_rating


@login_required
def rating_view(request):
    if not request.user.can_view_activity_score and not request.user.is_superuser:
        return HttpResponseForbidden(
            "Доступ к рейтингу активности закрыт для студентов."
        )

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

    ws.append(
        [
            "Место",
            "ФИО",
            "Комната",
            "Группа",
            "Дежурства (раз)",
            "Баллы за дежурства",
            "Мероприятия (раз)",
            "Баллы за мероприятия",
            "Сан. дни (раз)",
            "Баллы за сан. дни",
            "Акты (шт)",
            "Штраф",
            "ИТОГ",
        ]
    )

    for idx, row in enumerate(rating_rows, start=1):
        s = row["student"]
        ws.append(
            [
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
            ]
        )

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

    can_run_reminders = (
        request.user.role in {"commandant", "chairman", "secretary"}
        or request.user.is_superuser
    )

    if (
        request.method == "POST"
        and request.POST.get("action") == "run_reminders"
        and can_run_reminders
    ):
        from community.services import run_automated_reminders

        res = run_automated_reminders(actor=request.user)
        messages.success(
            request,
            f"Проверка завершена! Отправлено новых напоминаний: {res['total']} "
            f"(флюорография: {res['fluro']}, дежурства на завтра: {res['duty']}, оплата: {res['payment']}).",
        )
        return redirect("charts_dashboard")

    from accounts.models import Room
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
    repair_status_values = [
        status_counts.get(code, 0) for code, _ in RepairRequest.Status.choices
    ]

    cat_counts = dict(
        RepairRequest.objects.values_list("category").annotate(cnt=Count("id"))
    )
    repair_cat_labels = [label for code, label in RepairRequest.Category.choices]
    repair_cat_values = [
        cat_counts.get(code, 0) for code, _ in RepairRequest.Category.choices
    ]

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

    recent_events_qs = Event.objects.annotate(att_cnt=Count("attendances")).order_by(
        "-date", "-id"
    )[:10]
    recent_events_list = list(reversed(recent_events_qs))
    event_bar_labels = [
        f"{ev.title[:22]}… ({ev.date:%d.%m})"
        if len(ev.title) > 22
        else f"{ev.title} ({ev.date:%d.%m})"
        for ev in recent_events_list
    ]
    event_bar_values = [ev.att_cnt for ev in recent_events_list]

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
        "event_bar_labels": event_bar_labels,
        "event_bar_values": event_bar_values,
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


@login_required
def export_annual_report_docx(request):
    """Генерирует сводный годовой отчёт о работе студсовета и общежития (.docx)."""
    if not request.user.can_view_activity_score and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ запрещён.")

    from datetime import date
    from io import BytesIO

    from django.db.models import Avg
    from docx import Document

    from accounts.models import DormSettings, StudentProfile, ViolationAct
    from community.models import Event, EventAttendance, Initiative
    from maintenance.models import RepairRequest
    from schedules.models import DutyEntry, SanitaryCheck

    year = date.today().year
    cfg = DormSettings.get_solo()
    dorm_name = cfg.dorm_name if cfg else "ДАС № 2"
    uni_name = cfg.university_name if cfg else "ФГБОУ ВО «КНИТУ»"

    doc = Document()
    doc.add_heading("ОТЧЁТ О ПРОДЕЛАННОЙ РАБОТЕ СТУДЕНЧЕСКОГО СОВЕТА", level=1)
    doc.add_paragraph(
        f"{dorm_name} · {uni_name} · Сформирован: {date.today():%d.%m.%Y}"
    )

    # 1. Общие показатели
    doc.add_heading("1. Основные показатели", level=2)
    active_students = StudentProfile.objects.filter(
        is_evicted=False, approval_status=StudentProfile.ApprovalStatus.APPROVED
    ).count()
    events_year = (
        Event.objects.filter(date__year=year)
        .annotate(att_cnt=Count("attendances"))
        .order_by("-date")
    )
    total_att = EventAttendance.objects.filter(event__date__year=year).count()
    acts_cnt = ViolationAct.objects.filter(is_deleted=False, date__year=year).count()
    duties_done = DutyEntry.objects.filter(is_completed=True, date__year=year).count()
    repairs_done = RepairRequest.objects.filter(
        status=RepairRequest.Status.DONE, created_at__year=year
    ).count()
    ideas_done = Initiative.objects.filter(
        is_anonymous_appeal=False, status=Initiative.Status.DONE
    ).count()

    summary_rows = [
        ("Проживающих в базе", str(active_students)),
        (f"Проведено мероприятий за {year} г.", str(events_year.count())),
        ("Всего посещений (отметок на мероприятиях)", str(total_att)),
        ("Выполнено дежурств по графикам", str(duties_done)),
        ("Оформлено актов о нарушениях", str(acts_cnt)),
        ("Выполнено заявок на ремонт", str(repairs_done)),
        ("Реализовано инициатив из Предложки", str(ideas_done)),
    ]
    tbl = doc.add_table(rows=1, cols=2)
    tbl.style = "Table Grid"
    tbl.rows[0].cells[0].text = "Показатель"
    tbl.rows[0].cells[1].text = "Значение"
    for label, val in summary_rows:
        row = tbl.add_row().cells
        row[0].text = label
        row[1].text = val

    # 2. Перечень мероприятий
    doc.add_heading(f"2. Проведённые мероприятия ({year} г.)", level=2)
    if events_year:
        etbl = doc.add_table(rows=1, cols=4)
        etbl.style = "Table Grid"
        for i, h in enumerate(("Дата", "Название", "Категория", "Участников")):
            etbl.rows[0].cells[i].text = h
        for ev in events_year:
            row = etbl.add_row().cells
            row[0].text = ev.date.strftime("%d.%m.%Y")
            row[1].text = ev.title
            row[2].text = ev.get_category_display()
            row[3].text = str(ev.att_cnt)
    else:
        doc.add_paragraph("Мероприятий за текущий год не зафиксировано.")

    # 3. ТОП-5 самых чистых комнат
    doc.add_heading("3. Лучшие комнаты по итогам санитарных обходов", level=2)
    top_rooms = (
        SanitaryCheck.objects.filter(date__year=year)
        .values("room__number", "room__sector__name")
        .annotate(avg_score=Avg("score"), cnt=Count("id"))
        .order_by("-avg_score", "-cnt")[:5]
    )
    if top_rooms:
        for idx, r in enumerate(top_rooms, start=1):
            doc.add_paragraph(
                f"{idx}. Комната {r['room__number']} ({r['room__sector__name'] or '—'}) — "
                f"средний балл {round(r['avg_score'], 2)}/5 (проверок: {r['cnt']})"
            )
    else:
        doc.add_paragraph("Данных санитарных обходов за текущий год нет.")

    buf = BytesIO()
    doc.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    resp["Content-Disposition"] = f'attachment; filename="annual_report_{year}.docx"'
    return resp
