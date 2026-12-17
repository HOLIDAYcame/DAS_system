from collections import defaultdict

from .models import Room, StudentProfile


def _guess_gender(profile):
    """Определяет пол: сначала по явному полю gender, иначе — эвристика по отчеству."""
    if getattr(profile, "gender", ""):
        return profile.gender
    patr = (profile.user.patronymic or "").strip().lower()
    if patr.endswith(("вич", "оглы", "улы")):
        return "M"
    if patr.endswith(("вна", "чна", "кызы", "гызы")):
        return "F"
    return None


def get_active_residents_by_room():
    """Возвращает словарь {room_id: [StudentProfile, ...]} одним SQL-запросом."""
    residents_map = defaultdict(list)
    qs = StudentProfile.objects.select_related("user", "room").filter(
        is_evicted=False,
        approval_status=StudentProfile.ApprovalStatus.APPROVED,
        room__isnull=False,
    )
    for sp in qs:
        residents_map[sp.room_id].append(sp)
    return residents_map


def recommend_rooms_for_student(profile, rooms=None, residents_map=None, top_n=3):
    """
    Подбирает ТОП-N оптимальных свободных комнат для студента.
    Возвращает список словарей: {room, free_beds, score, reasons}.
    """
    if rooms is None:
        rooms = list(Room.objects.select_related("sector").order_by("floor", "number"))
    if residents_map is None:
        residents_map = get_active_residents_by_room()

    student_gender = _guess_gender(profile)
    student_inst = (profile.institute or "").strip().lower()
    student_group = (profile.group_number or "").strip().lower()
    student_course = profile.course or 1

    scored = []

    for room in rooms:
        residents = residents_map.get(room.id, [])
        free_beds = room.capacity - len(residents)
        if free_beds <= 0:
            continue

        # Проверка совместимости по полу
        if student_gender and residents:
            room_genders = {_guess_gender(r) for r in residents}
            room_genders.discard(None)
            if room_genders and student_gender not in room_genders:
                continue

        score = 10
        reasons = []

        if not residents:
            score += 5
            reasons.append("свободная комната")
        else:
            same_group = 0
            same_inst = 0
            same_course = 0
            near_course = 0

            for r in residents:
                if (
                    student_group
                    and (r.group_number or "").strip().lower() == student_group
                ):
                    same_group += 1
                if student_inst and (r.institute or "").strip().lower() == student_inst:
                    same_inst += 1
                if r.course == student_course:
                    same_course += 1
                elif abs((r.course or 1) - student_course) == 1:
                    near_course += 1

            if same_group:
                score += 35 * same_group
                reasons.append(f"одногруппники ({same_group})")
            if same_inst:
                score += 25 * same_inst
                reasons.append(f"тот же институт ({same_inst})")
            if same_course:
                score += 20 * same_course
                reasons.append(f"{student_course}-й курс ({same_course})")
            elif near_course:
                score += 8 * near_course
                reasons.append("смежный курс")

            # Небольшой бонус за уплотнение (чтобы не оставлять полупустые комнаты)
            score += 8

        if not reasons:
            reasons.append(f"свободно мест: {free_beds}")

        scored.append(
            {
                "room": room,
                "free_beds": free_beds,
                "occupied": len(residents),
                "score": score,
                "reasons": ", ".join(reasons),
            }
        )

    scored.sort(key=lambda x: (-x["score"], x["room"].floor, x["room"].number))
    return scored[:top_n]
