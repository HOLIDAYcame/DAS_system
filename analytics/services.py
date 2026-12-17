from django.db.models import Count, Sum

from accounts.models import Sector, StudentProfile, ViolationAct
from community.models import Event, EventAttendance
from schedules.models import DutyEntry, SanitaryCheck

DUTY_POINTS = 8
ACT_PENALTY = 10


def calculate_activity_rating(sector_id=None):
    """
    Рассчитывает рейтинг активности (аттестацию) студентов,
    динамическую статистику по выбранному участку и сравнение участков.
    """
    base_students_qs = StudentProfile.objects.select_related(
        "user", "room", "room__sector"
    ).filter(
        is_evicted=False,
        approval_status=StudentProfile.ApprovalStatus.APPROVED,
    )

    students_qs = (
        base_students_qs.filter(room__sector_id=sector_id)
        if sector_id
        else base_students_qs
    )

    # Выполненные дежурства по комнатам
    duties_by_room = dict(
        DutyEntry.objects.filter(is_completed=True)
        .values_list("room_id")
        .annotate(cnt=Count("id"))
    )

    # Оценки чистоты комнат из журнала сансектора
    sanitary_checks_by_room = {
        row["room_id"]: (row["cnt"], row["pts"] or 0)
        for row in SanitaryCheck.objects.values("room_id").annotate(
            cnt=Count("id"), pts=Sum("score")
        )
    }

    # Посещения обычных мероприятий и сан. дней
    event_stats = {}
    sanitary_stats = {}
    for row in EventAttendance.objects.values("student_id", "event__category").annotate(
        cnt=Count("id"), pts=Sum("points_awarded")
    ):
        sid = row["student_id"]
        if row["event__category"] == Event.Category.SANITARY:
            sanitary_stats[sid] = (row["cnt"], row["pts"] or 0)
        else:
            prev_cnt, prev_pts = event_stats.get(sid, (0, 0))
            event_stats[sid] = (prev_cnt + row["cnt"], prev_pts + (row["pts"] or 0))

    # Количество актов по студентам
    acts_by_student = dict(
        ViolationAct.objects.filter(is_deleted=False)
        .values_list("student_id")
        .annotate(cnt=Count("id"))
    )

    def _build_row(s):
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

        return {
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
        }

    rating_rows = [_build_row(s) for s in students_qs]
    rating_rows.sort(key=lambda x: x["total_score"], reverse=True)

    # Динамическая статистика строго по выбранному участку (или по всему ДАСу)
    total_students = len(rating_rows)
    active_students_cnt = sum(1 for r in rating_rows if r["events_cnt"] > 0)
    total_event_visits = sum(r["events_cnt"] for r in rating_rows)
    total_acts = sum(r["acts_cnt"] for r in rating_rows)

    activity_percent = (
        round((active_students_cnt / total_students) * 100, 1) if total_students else 0
    )
    avg_events_per_student = (
        round(total_event_visits / total_students, 2) if total_students else 0
    )
    avg_score = (
        round(sum(r["total_score"] for r in rating_rows) / total_students, 1)
        if total_students
        else 0
    )

    duties_qs = DutyEntry.objects.filter(is_completed=True)
    if sector_id:
        duties_qs = duties_qs.filter(sector_id=sector_id)

    # Сравнение активности по всем участкам (этажам/крыльям)
    sector_comparison = []
    if not sector_id:
        all_rows = rating_rows
        by_sector = {}
        for r in all_rows:
            sec = r["student"].room.sector if r["student"].room else None
            if not sec:
                continue
            by_sector.setdefault(sec.id, {"sector": sec, "rows": []})["rows"].append(r)

        for sec in Sector.objects.all():
            sec_rows = by_sector.get(sec.id, {}).get("rows", [])
            cnt = len(sec_rows)
            act_cnt = sum(1 for r in sec_rows if r["events_cnt"] > 0)
            visits = sum(r["events_cnt"] for r in sec_rows)
            acts = sum(r["acts_cnt"] for r in sec_rows)
            pct = round((act_cnt / cnt) * 100, 1) if cnt else 0
            avg_sc = (
                round(sum(r["total_score"] for r in sec_rows) / cnt, 1) if cnt else 0
            )
            sector_comparison.append(
                {
                    "sector": sec,
                    "students_cnt": cnt,
                    "active_cnt": act_cnt,
                    "visits_cnt": visits,
                    "activity_pct": pct,
                    "acts_cnt": acts,
                    "avg_score": avg_sc,
                }
            )
        sector_comparison.sort(key=lambda x: x["activity_pct"], reverse=True)

    dorm_stats = {
        "total_students": total_students,
        "active_students_cnt": active_students_cnt,
        "activity_percent": activity_percent,
        "total_event_visits": total_event_visits,
        "avg_events_per_student": avg_events_per_student,
        "total_completed_duties": duties_qs.count(),
        "total_acts": ViolationAct.objects.filter(is_deleted=False).count(),
        "avg_score": avg_score,
        "sector_comparison": sector_comparison,
    }

    return rating_rows, dorm_stats
