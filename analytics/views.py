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