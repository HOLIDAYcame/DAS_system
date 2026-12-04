from django.db.models import Count, Sum
from accounts.models import StudentProfile, ViolationAct
from community.models import Event, EventAttendance
from schedules.models import DutyEntry, SanitaryCheck

DUTY_POINTS = 8
ACT_PENALTY = 40


def calculate_activity_rating(sector_id=None):
    """
    Рассчитывает рейтинг активности (аттестацию) студентов
    и общую статистику по общежитию.
    """
    students_qs = StudentProfile.objects.select_related(
        "user", "room", "room__sector"
    ).filter(is_evicted=False)

    if sector_id:
        students_qs = students_qs.filter(room__sector_id=sector_id)

    # Считаем выполненные дежурства по комнатам
    duties_by_room = dict(
        DutyEntry.objects.filter(is_completed=True)
        .values_list("room_id")
        .annotate(cnt=Count("id"))
    )

    sanitary_checks_by_room = {
    row["room_id"]: (row["cnt"], row["pts"] or 0)
    for row in SanitaryCheck.objects.values("room_id").annotate(
        cnt=Count("id"), pts=Sum("score")
    )
    }

    # Считаем посещения обычных мероприятий и сан. дней
    event_stats = {}
    sanitary_stats = {}
    for row in (
        EventAttendance.objects.values("student_id", "event__category")
        .annotate(cnt=Count("id"), pts=Sum("points_awarded"))
    ):
        sid = row["student_id"]
        if row["event__category"] == Event.Category.SANITARY:
            sanitary_stats[sid] = (row["cnt"], row["pts"] or 0)
        else:
            prev_cnt, prev_pts = event_stats.get(sid, (0, 0))
            event_stats[sid] = (prev_cnt + row["cnt"], prev_pts + (row["pts"] or 0))

    # Считаем количество актов по студентам
    acts_by_student = dict(
        ViolationAct.objects.values_list("student_id").annotate(cnt=Count("id"))
    )

    rating_rows = []
    for s in students_qs:
        duties_cnt = duties_by_room.get(s.room_id, 0) if s.room_id else 0
        duties_pts = duties_cnt * DUTY_POINTS

        ev_cnt, ev_pts = event_stats.get(s.id, (0, 0))
        san_cnt, san_pts = sanitary_stats.get(s.id, (0, 0))
        if s.room_id and s.room_id in sanitary_checks_by_room:
            chk_cnt, chk_pts = sanitary_checks_by_room[s.room_id]
            san_cnt += chk_cnt
            san_pts += chk_pts

        acts_cnt = acts_by_student.get(s.id, 0)
        penalty_pts = acts_cnt * ACT_PENALTY

        total_score = duties_pts + ev_pts + san_pts - penalty_pts

        rating_rows.append({
            "student": s,
            "duties_cnt": duties_cnt,
            "duties_pts": duties_pts,
            "events_cnt": ev_cnt,
            "events_pts": ev_pts,
            "sanitary_cnt": san_cnt,
            "sanitary_pts": san_pts,
            "acts_cnt": acts_cnt,
            "penalty_pts": -penalty_pts if penalty_pts else 0,
            "total_score": total_score,
        })

    # Сортируем от самого высокого балла к низкому
    rating_rows.sort(key=lambda x: x["total_score"], reverse=True)

    # Общая статистика общежития
    avg_score = (
        round(sum(r["total_score"] for r in rating_rows) / len(rating_rows), 1)
        if rating_rows
        else 0
    )
    dorm_stats = {
        "total_students": len(rating_rows),
        "total_events": Event.objects.exclude(category=Event.Category.SANITARY).count(),
        "total_sanitary_days": Event.objects.filter(category=Event.Category.SANITARY).count(),
        "total_completed_duties": DutyEntry.objects.filter(is_completed=True).count(),
        "total_acts": ViolationAct.objects.count(),
        "avg_score": avg_score,
    }

    return rating_rows, dorm_stats