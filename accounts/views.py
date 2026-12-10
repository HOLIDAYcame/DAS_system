import openpyxl
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.db.models import Q
from datetime import date, datetime
from .models import DormSettings, Room, StudentProfile, User, ViolationAct
from community.models import EventAttendance, MerchReward


def _can_view_students_db(user):
    return user.role in {"commandant", "chairman", "secretary"} or user.is_superuser


@login_required
def dashboard(request):
    from community.models import Event, NewsPost, Notification
    from maintenance.models import RepairRequest
    from schedules.models import DutyEntry
    from django.db.models import Count
    from community.models import (
        DashboardPoll,
        DashboardPollVote,
        Event,
        EventAttendance,
        MerchReward,
        NewsPost,
        Notification,
        QuizAnswer,
    )
    from community.views import get_today_quiz_question

    today = date.today()
    profile = getattr(request.user, "student_profile", None)
    is_staff_role = request.user.role != "student" or request.user.is_superuser

    # Общие виджеты для всех
    latest_post = NewsPost.objects.select_related("author").first()
    upcoming_event = Event.objects.filter(date__gte=today).order_by("date").first()
    recent_notifications = Notification.objects.select_related("sender").filter(
        recipient=request.user
    )[:3]
    last_repair = RepairRequest.objects.filter(author=request.user).first()

    # Ближайшее дежурство по комнате студента
    next_duty = None
    if profile and profile.room:
        next_duty = (
            DutyEntry.objects.filter(room=profile.room, date__gte=today, is_completed=False)
            .order_by("date")
            .first()
        )

    # Цифровая карта активности (N кружочков-печатей → раздатка)
    merch_progress = None
    if profile:
        dorm_cfg = DormSettings.get_solo()
        target = max(1, dorm_cfg.merch_milestone_step if dorm_cfg else 5)
        attended_cnt = EventAttendance.objects.filter(student=profile).count()
        unclaimed_rewards = MerchReward.objects.filter(student=profile, is_claimed=False).count()
        step = attended_cnt % target
        # Если студент только что собрал все N печатей и ещё не забрал подарок — показываем полную карту
        filled_count = target if (attended_cnt > 0 and step == 0 and unclaimed_rewards > 0) else step
        slots = [{"num": i, "filled": i <= filled_count} for i in range(1, target + 1)]
        merch_progress = {
            "total": attended_cnt,
            "target": target,
            "filled": filled_count,
            "left": max(0, target - filled_count),
            "slots": slots,
            "unclaimed": unclaimed_rewards,
        }

    # Оперативная сводка для студсовета и коменданта
    staff_stats = None
    if is_staff_role:
        active_approved = StudentProfile.objects.filter(
            is_evicted=False, approval_status=StudentProfile.ApprovalStatus.APPROVED
        )
        staff_stats = {
            "pending_regs": StudentProfile.objects.filter(
                approval_status=StudentProfile.ApprovalStatus.PENDING
            ).count(),
            "active_evictions": StudentProfile.objects.filter(
                is_evicted=False, eviction_in_progress=True
            ).count(),
            "new_repairs": RepairRequest.objects.filter(status=RepairRequest.Status.NEW).count(),
            "med_issues": active_approved.filter(
                Q(med_086_date__isnull=True)
                | Q(fluorography_until__isnull=True)
                | Q(fluorography_until__lt=today)
            ).count(),
        }

    # Виджет «Вопрос дня по Правовухе» (только для студсовета и администрации)
    daily_quiz = None
    if is_staff_role:
        today_q = get_today_quiz_question()
        if today_q:
            today_ans = QuizAnswer.objects.filter(user=request.user, answered_date=today).first()
            daily_quiz = {"question": today_q, "answer": today_ans}

    # Активные опросники на Главной (для всех пользователей)
    active_polls = []
    for poll in DashboardPoll.objects.filter(is_active=True).prefetch_related("options")[:2]:
        user_vote = DashboardPollVote.objects.filter(poll=poll, user=request.user).first()
        counts = dict(
            DashboardPollVote.objects.filter(poll=poll)
            .values_list("option_id")
            .annotate(cnt=Count("id"))
        )
        total = sum(counts.values())
        opts = []
        for opt in poll.options.all():
            c = counts.get(opt.id, 0)
            pct = round((c / total) * 100, 1) if total else 0
            opts.append({"option": opt, "votes": c, "percent": pct})
        active_polls.append({
            "poll": poll,
            "options": opts,
            "total_votes": total,
            "user_vote": user_vote,
        })

    return render(
        request,
        "accounts/dashboard.html",
        {
            "profile": profile,
            "is_staff_role": is_staff_role,
            "latest_post": latest_post,
            "upcoming_event": upcoming_event,
            "next_duty": next_duty,
            "recent_notifications": recent_notifications,
            "last_repair": last_repair,
            "staff_stats": staff_stats,
            "merch_progress": merch_progress,
            "today_quiz_question": get_today_quiz_question(),
            "daily_quiz": daily_quiz,
            "active_polls": active_polls,
        },
    )


@login_required
def student_database(request):
    if not _can_view_students_db(request.user):
        return HttpResponseForbidden("Доступ запрещен")

    students_qs = StudentProfile.objects.select_related(
        "user", "room", "room__sector"
    ).filter(
        is_evicted=False,
        approval_status=StudentProfile.ApprovalStatus.APPROVED,
    )

    today = date.today()
    q = request.GET.get("q", "").strip()
    q_lower = q.lower()
    sort_by = request.GET.get("sort", "room")
    direction = request.GET.get("dir", "asc")
    reverse = direction == "desc"

    students = []
    for s in students_qs:
        s.has_debt_or_med_issue = (
            s.payment_amount <= 0
            or not s.med_086_date
            or not s.fluorography_until
            or s.fluorography_until < today
        )
        if q_lower:
            haystack = " ".join([
                s.user.full_name,
                s.room.number if s.room else "",
                s.room.sector.name if s.room and s.room.sector else "",
                s.institute or "",
                s.group_number or "",
                s.user.phone or "",
                s.passport_number or "",
                s.snils or "",
                s.contract_number or "",
                s.origin or "",
                s.home_address or "",
            ]).lower()
            if q_lower not in haystack:
                continue
        students.append(s)

    def _room_key(s):
        num = s.room.number if s.room else ""
        return (0, int(num)) if num.isdigit() else (1, num.lower() or "яяя")

    min_date = date(1900, 1, 1)
    sort_keys = {
        "id": lambda s: s.id,
        "in_folder": lambda s: s.in_folder,
        "name": lambda s: s.user.full_name.lower(),
        "room": _room_key,
        "institute": lambda s: (s.institute or "").lower(),
        "group": lambda s: (s.group_number or "").lower(),
        "course": lambda s: s.course or 0,
        "funding": lambda s: s.get_funding_type_display().lower(),
        "birth_date": lambda s: s.birth_date or min_date,
        "check_in": lambda s: s.check_in_date or min_date,
        "med_086": lambda s: s.med_086_date or min_date,
        "fluro": lambda s: s.fluorography_date or min_date,
        "payment": lambda s: float(s.payment_amount or 0),
        "contract": lambda s: (s.contract_number or "").lower(),
    }
    students.sort(key=sort_keys.get(sort_by, _room_key), reverse=reverse)

    return render(
        request,
        "accounts/student_database.html",
        {
            "students": students,
            "q": q,
            "sort_by": sort_by,
            "direction": direction,
            "next_dir": "desc" if direction == "asc" else "asc",
        },
    )


@login_required
def export_students_excel(request):
    if not _can_view_students_db(request.user):
        return HttpResponseForbidden("Доступ запрещен")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "База студентов"

    headers = [
        "ID", "В папке", "ФИО", "Комната", "Институт", "Группа", "Курс",
        "Основа", "Паспорт", "Регион", "Дата рождения", "Телефон",
        "Заселение", "086/у", "Дата флюорографии", "Оплата", "СНИЛС",
        "Дерматолог", "Договор",
    ]
    ws.append(headers)

    students = StudentProfile.objects.select_related("user", "room").filter(is_evicted=False)
    for s in students:
        ws.append([
            s.id,
            "да" if s.in_folder else "нет",
            s.user.full_name,
            s.room.number if s.room else "",
            s.institute,
            s.group_number,
            s.course,
            s.get_funding_type_display(),
            s.passport_number,
            s.origin,
            s.birth_date.strftime("%d.%m.%Y") if s.birth_date else "",
            s.user.phone,
            s.check_in_date.strftime("%d.%m.%Y") if s.check_in_date else "",
            s.med_086_date.strftime("%d.%m.%Y") if s.med_086_date else "",
            s.fluorography_date.strftime("%d.%m.%Y") if s.fluorography_date else "",
            float(s.payment_amount),
            s.snils,
            "да" if s.has_dermatologist else "нет",
            s.contract_number,
        ])


    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = 'attachment; filename="students_db.xlsx"'
    wb.save(response)
    return response

@login_required
def acts_list(request):
    if request.user.role == "student" and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    can_delete = request.user.role in {"commandant", "chairman"} or request.user.is_superuser

    if request.method == "POST":
        action = request.POST.get("action", "create")

        if action == "delete" and can_delete:
            act_id = request.POST.get("act_id")
            ViolationAct.objects.filter(id=act_id).delete()
            messages.info(request, "Акт удалён.")
            return redirect("acts_list")

        if action == "create":
            student_id = request.POST.get("student_id")
            reason = request.POST.get("reason", "").strip()
            description = request.POST.get("description", "").strip()
            student = StudentProfile.objects.filter(id=student_id).first()
            if student and reason:
                ViolationAct.objects.create(
                    student=student,
                    reason=reason,
                    description=description,
                    issued_by=request.user,
                )
                messages.success(request, f"Акт на {student.user.full_name} оформлен (−10 баллов).")
            return redirect("acts_list")

    q = request.GET.get("q", "").strip()
    acts_qs = ViolationAct.objects.select_related(
        "student__user", "student__room", "issued_by"
    ).all()

    if q:
        q_lower = q.lower()
        acts = [
            a for a in acts_qs
            if q_lower in f"{a.student.user.full_name} {a.student.room.number if a.student.room else ''} {a.reason} {a.description}".lower()
        ]
    else:
        acts = list(acts_qs)

    students = (
        StudentProfile.objects.select_related("user", "room")
        .filter(is_evicted=False, approval_status=StudentProfile.ApprovalStatus.APPROVED)
        .order_by("room__number", "user__last_name")
    )

    return render(
        request,
        "accounts/acts_list.html",
        {
            "acts": acts,
            "students": students,
            "q": q,
            "can_delete": can_delete,
        },
    )

@login_required
def act_print(request, act_id):
    if request.user.role == "student" and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ запрещен.")

    act = get_object_or_404(
        ViolationAct.objects.select_related("student__user", "student__room", "issued_by"),
        id=act_id,
    )
    return render(request, "accounts/act_print.html", {"act": act})

def _parse_excel_date(val):
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, str):
        val = val.strip()
        for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(val, fmt).date()
            except ValueError:
                continue
    return None


def _parse_bool(val):
    return str(val or "").strip().lower() in {"да", "yes", "true", "1", "+"}

def _clean_room_number(val):
    if val is None:
        return ""
    if isinstance(val, (int, float)):
        return str(int(val))
    s = str(val).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


@login_required
def import_students_excel(request):
    if not _can_view_students_db(request.user):
        return HttpResponseForbidden("Доступ запрещен")

    if request.method == "POST" and request.FILES.get("excel_file"):
        excel_file = request.FILES["excel_file"]
        wb = openpyxl.load_workbook(excel_file, data_only=True)
        ws = wb.active

        created_count = 0
        updated_count = 0

        for idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
            if not row or len(row) < 3 or not row[2]:
                continue  # Пропускаем пустые строки без ФИО

            fio = str(row[2]).strip()
            parts = fio.split()
            last_name = parts[0] if len(parts) > 0 else fio
            first_name = parts[1] if len(parts) > 1 else ""
            patronymic = parts[2] if len(parts) > 2 else ""

            # Комната и этаж (по первой цифре номера комнаты)
            room_val = _clean_room_number(row[3]) if len(row) > 3 else ""
            room = None
            if room_val:
                floor = int(room_val[0]) if room_val[0].isdigit() else 1
                room, _ = Room.objects.get_or_create(
                    number=room_val, defaults={"floor": floor, "capacity": 3}
                )

            # Основа обучения
            fund_raw = str(row[7] or "").strip().lower() if len(row) > 7 else ""
            if "в/б" in fund_raw or "внеб" in fund_raw:
                funding = StudentProfile.FundingType.CONTRACT
            elif "г/л" in fund_raw or "линия" in fund_raw:
                funding = StudentProfile.FundingType.STATE_LINE
            elif "цел" in fund_raw:
                funding = StudentProfile.FundingType.TARGET
            else:
                funding = StudentProfile.FundingType.BUDGET

            # Курс и оплата
            try:
                course = int(row[6]) if len(row) > 6 and row[6] else 1
            except (ValueError, TypeError):
                course = 1

            try:
                payment = float(str(row[15]).replace(" ", "").replace(",", ".")) if len(row) > 15 and row[15] else 0
            except (ValueError, TypeError):
                payment = 0

            # Создаем или находим пользователя
            username = f"imp_{idx}_{room_val or '0'}"
            user, u_created = User.objects.get_or_create(
                username=username,
                defaults={
                    "last_name": last_name,
                    "first_name": first_name,
                    "patronymic": patronymic,
                    "role": User.Role.STUDENT,
                    "phone": str(row[11] or "").strip() if len(row) > 11 else "",
                },
            )
            if u_created:
                user.set_password("12345")
                user.save()

            profile_data = {
                "in_folder": _parse_bool(row[1]) if len(row) > 1 else False,
                "room": room,
                "institute": str(row[4] or "").strip() if len(row) > 4 else "",
                "group_number": str(row[5] or "").strip() if len(row) > 5 else "",
                "course": course,
                "funding_type": funding,
                "passport_number": str(row[8] or "").strip() if len(row) > 8 else "",
                "origin": str(row[9] or "").strip() if len(row) > 9 else "",
                "birth_date": _parse_excel_date(row[10]) if len(row) > 10 else None,
                "check_in_date": _parse_excel_date(row[12]) if len(row) > 12 else None,
                "med_086_date": _parse_excel_date(row[13]) if len(row) > 13 else None,
                "fluorography_until": _parse_excel_date(row[14]) if len(row) > 14 else None,
                "payment_amount": payment,
                "snils": str(row[17] or "").strip() if len(row) > 17 else "",
                "has_dermatologist": _parse_bool(row[19]) if len(row) > 19 else False,
                "contract_number": str(row[20] or "").strip() if len(row) > 20 else "",
            }

            profile, p_created = StudentProfile.objects.update_or_create(
                user=user, defaults=profile_data
            )
            if p_created:
                created_count += 1
            else:
                updated_count += 1

            # Если в колонке АКТЫ (S / индекс 18) есть текст — создаем акт
            act_text = str(row[18] or "").strip() if len(row) > 18 else ""
            if act_text and act_text.lower() not in {"нет", "0", "-"}:
                ViolationAct.objects.get_or_create(
                    student=profile,
                    reason=act_text[:250],
                    defaults={"issued_by": request.user},
                )

        messages.success(
            request, f"Импорт завершен: добавлено {created_count}, обновлено {updated_count} записей."
        )

    return redirect("student_database")

@login_required
def import_sectors_excel(request):
    if not _can_view_students_db(request.user):
        return HttpResponseForbidden("Доступ запрещен")

    if request.method == "POST" and request.FILES.get("sectors_file"):
        # 1. Сначала чистим существующие комнаты от хвоста ".0"
        for bad_room in Room.objects.filter(number__endswith=".0"):
            clean_num = bad_room.number[:-2]
            good_room = Room.objects.filter(number=clean_num).first()
            if good_room:
                StudentProfile.objects.filter(room=bad_room).update(room=good_room)
                bad_room.delete()
            else:
                bad_room.number = clean_num
                bad_room.save()

        # 2. Читаем все вкладки (кроме "ВСЕ") и привязываем комнаты к участкам
        from .models import Sector
        wb = openpyxl.load_workbook(request.FILES["sectors_file"], data_only=True)
        sectors_count = 0
        rooms_linked = 0

        for sheet_name in wb.sheetnames:
            name_clean = sheet_name.strip()
            if name_clean.lower() in {"все", "итого", "сводка"}:
                continue

            sector, created = Sector.objects.get_or_create(name=name_clean)
            if created:
                sectors_count += 1

            ws = wb[sheet_name]
            seen_rooms = set()
            for row in ws.iter_rows(min_row=2, values_only=True):
                if not row or len(row) < 3 or not row[2]:
                    continue
                room_num = _clean_room_number(row[2])
                if not room_num or room_num in seen_rooms:
                    continue
                seen_rooms.add(room_num)

                floor = int(room_num[0]) if room_num[0].isdigit() else 1
                room, _ = Room.objects.get_or_create(
                    number=room_num,
                    defaults={"floor": floor, "sector": sector, "capacity": 3},
                )
                if room.sector_id != sector.id:
                    room.sector = sector
                    room.save()
                rooms_linked += 1

        messages.success(
            request,
            f"Участки обновлены! Новых участков: {sectors_count}, распределено комнат: {rooms_linked}.",
        )

    return redirect("student_database")

def register_student(request):
    """Публичная регистрация студента при заселении (с отправкой на проверку)."""
    if request.user.is_authenticated:
        return redirect("dashboard")

    rooms = Room.objects.all().order_by("number")
    error = None

    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        password2 = request.POST.get("password2", "")

        last_name = request.POST.get("last_name", "").strip()
        first_name = request.POST.get("first_name", "").strip()
        patronymic = request.POST.get("patronymic", "").strip()
        phone = request.POST.get("phone", "").strip()

        marital_status = request.POST.get("marital_status", StudentProfile.MaritalStatus.SINGLE)
        group_number = request.POST.get("group_number", "").strip()
        birth_date = request.POST.get("birth_date") or None
        med_086_date = request.POST.get("med_086_date") or None
        fluorography_date = request.POST.get("fluorography_date") or None
        passport_number = request.POST.get("passport_number", "").strip()
        home_address = request.POST.get("home_address", "").strip()
        dorm_number = int(request.POST.get("dorm_number") or 2)
        course = int(request.POST.get("course") or 1)
        room_id = request.POST.get("room_id") or None

        required_files = [
            "doc_med_086",
            "doc_payment_receipt",
            "doc_passport",
            "doc_fluorography",
            "doc_snils",
            "doc_dermatologist",
        ]

        if not username or not password:
            error = "Укажите логин и пароль."
        elif password != password2:
            error = "Пароли не совпадают."
        elif len(password) < 5:
            error = "Пароль должен быть не короче 5 символов."
        elif User.objects.filter(username=username).exists():
            error = "Пользователь с таким логином уже существует."
        elif not all(request.FILES.get(f) for f in required_files):
            error = "Необходимо прикрепить все 6 обязательных документов."
        else:
            user = User.objects.create_user(
                username=username,
                password=password,
                last_name=last_name,
                first_name=first_name,
                patronymic=patronymic,
                phone=phone,
                role=User.Role.STUDENT,
                is_active=False,  # Доступ закрыт до одобрения
            )

            room = Room.objects.filter(id=room_id).first() if room_id else None

            StudentProfile.objects.create(
                user=user,
                room=room,
                marital_status=marital_status,
                group_number=group_number,
                birth_date=birth_date,
                med_086_date=med_086_date,
                fluorography_until=fluorography_until,
                has_dermatologist=True,  # т.к. скан справки прикреплен
                check_in_date=date.today(),  # Автоматически сегодняшняя дата
                passport_number=passport_number,
                home_address=home_address,
                dorm_number=dorm_number,
                course=course,
                doc_med_086=request.FILES["doc_med_086"],
                doc_payment_receipt=request.FILES["doc_payment_receipt"],
                doc_passport=request.FILES["doc_passport"],
                doc_fluorography=request.FILES["doc_fluorography"],
                doc_snils=request.FILES["doc_snils"],
                doc_dermatologist=request.FILES["doc_dermatologist"],
                approval_status=StudentProfile.ApprovalStatus.PENDING,
            )

            return render(request, "accounts/register_done.html", {"full_name": user.full_name})

    return render(
        request,
        "accounts/register.html",
        {
            "rooms": rooms,
            "marital_choices": StudentProfile.MaritalStatus.choices,
            "error": error,
            "today": date.today(),
            "post": request.POST,
        },
    )


@login_required
def pending_registrations(request):
    """Панель проверки и редактирования заявок на заселение перед добавлением в базу."""
    if request.user.role == "student" and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    if request.method == "POST":
        profile_id = request.POST.get("profile_id")
        action = request.POST.get("action")
        profile = get_object_or_404(StudentProfile.objects.select_related("user"), id=profile_id)

        if action == "approve":
            # 1. Сохраняем возможные правки в User
            u = profile.user
            u.last_name = request.POST.get("last_name", u.last_name).strip()
            u.first_name = request.POST.get("first_name", u.first_name).strip()
            u.patronymic = request.POST.get("patronymic", u.patronymic).strip()
            u.phone = request.POST.get("phone", u.phone).strip()
            u.is_active = True
            u.save()

            # 2. Сохраняем правки и поля для базы в StudentProfile
            room_id = request.POST.get("room_id")
            profile.room = Room.objects.filter(id=room_id).first() if room_id else None
            profile.group_number = request.POST.get("group_number", "").strip()
            profile.institute = request.POST.get("institute", "").strip()
            profile.course = int(request.POST.get("course") or 1)
            profile.dorm_number = int(request.POST.get("dorm_number") or 2)
            profile.marital_status = request.POST.get("marital_status", profile.marital_status)
            profile.funding_type = request.POST.get("funding_type", profile.funding_type)
            profile.birth_date = request.POST.get("birth_date") or None
            profile.passport_number = request.POST.get("passport_number", "").strip()
            profile.snils = request.POST.get("snils", "").strip()
            profile.home_address = request.POST.get("home_address", "").strip()
            profile.med_086_date = request.POST.get("med_086_date") or None
            profile.fluorography_date = request.POST.get("fluorography_date") or None
            profile.contract_number = request.POST.get("contract_number", "").strip()

            try:
                profile.payment_amount = float(str(request.POST.get("payment_amount") or 0).replace(",", "."))
            except ValueError:
                profile.payment_amount = 0

            profile.has_dermatologist = request.POST.get("has_dermatologist") == "on"
            profile.in_folder = request.POST.get("in_folder") == "on"
            profile.approval_status = StudentProfile.ApprovalStatus.APPROVED
            profile.save()

            messages.success(request, f"Студент {u.full_name} одобрен, добавлен в базу и получил доступ к системе.")

        elif action == "reject":
            profile.approval_status = StudentProfile.ApprovalStatus.REJECTED
            profile.save()
            profile.user.is_active = False
            profile.user.save()
            messages.warning(request, f"Заявка студента {profile.user.full_name} отклонена.")

        return redirect("pending_registrations")

    q = request.GET.get("q", "").strip()
    sort_by = request.GET.get("sort", "newest")

    pending_qs = StudentProfile.objects.select_related("user", "room").filter(
        approval_status=StudentProfile.ApprovalStatus.PENDING
    )

    if q:
        q_lower = q.lower()
        pending = [
            p for p in pending_qs
            if q_lower in f"{p.user.full_name} {p.user.username} {p.group_number} {p.user.phone} {p.passport_number} {p.room.number if p.room else ''}".lower()
        ]
    else:
        pending = list(pending_qs)

    if sort_by == "oldest":
        pending.sort(key=lambda p: p.id)
    elif sort_by == "name":
        pending.sort(key=lambda p: p.user.full_name.lower())
    elif sort_by == "course":
        pending.sort(key=lambda p: (p.course, p.user.full_name.lower()))
    elif sort_by == "group":
        pending.sort(key=lambda p: ((p.group_number or "").lower(), p.user.full_name.lower()))
    else:
        pending.sort(key=lambda p: p.id, reverse=True)

    rooms = Room.objects.all().order_by("number")

    return render(
        request,
        "accounts/pending_registrations.html",
        {
            "pending_list": pending,
            "rooms": rooms,
            "marital_choices": StudentProfile.MaritalStatus.choices,
            "funding_choices": StudentProfile.FundingType.choices,
            "q": q,
            "sort_by": sort_by,
        },
    )

@login_required
def eviction_hub(request):
    """Управление выселением (обходной лист) и база выселившихся студентов."""
    if request.user.role == "student" and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    if request.method == "POST":
        action = request.POST.get("action")
        profile_id = request.POST.get("profile_id")
        profile = get_object_or_404(StudentProfile.objects.select_related("user", "room"), id=profile_id)

        if action == "start_eviction":
            profile.eviction_in_progress = True
            profile.eviction_reason = request.POST.get("reason", "").strip() or "По собственному желанию"
            profile.save()
            messages.info(request, f"Открыт обходной лист на выселение: {profile.user.full_name}.")

        elif action == "cancel_eviction":
            profile.eviction_in_progress = False
            profile.linen_returned = False
            profile.room_inspected = False
            profile.room_inspected_by = None
            profile.save()
            messages.info(request, f"Выселение для {profile.user.full_name} отменено.")

        elif action == "toggle_linen":
            profile.linen_returned = not profile.linen_returned
            profile.save()
            status_txt = "отмечена" if profile.linen_returned else "снята"
            messages.success(request, f"Сдача постельного белья ({profile.user.full_name}) {status_txt}.")

        elif action == "toggle_room":
            if profile.room_inspected:
                profile.room_inspected = False
                profile.room_inspected_by = None
                messages.info(request, f"Отметка о приёмке комнаты снята ({profile.user.full_name}).")
            else:
                profile.room_inspected = True
                profile.room_inspected_by = request.user
                messages.success(
                    request,
                    f"Комната принята ({profile.user.full_name}). Проверяющий: {request.user.full_name}.",
                )
            profile.save()

        elif action == "finalize_eviction":
            if not (profile.linen_returned and profile.room_inspected):
                messages.error(
                    request,
                    "Нельзя завершить выселение: необходимо сдать постельное бельё и принять комнату.",
                )
            else:
                profile.evicted_from_room = profile.room.number if profile.room else ""
                profile.room = None
                profile.is_evicted = True
                profile.eviction_in_progress = False
                profile.eviction_date = date.today()
                profile.save()

                profile.user.is_active = False
                profile.user.save()
                messages.success(
                    request,
                    f"Студент {profile.user.full_name} выселен, удалён из основной базы и перенесён в архив.",
                )

        elif action == "restore_student":
            profile.is_evicted = False
            profile.eviction_in_progress = False
            profile.linen_returned = False
            profile.room_inspected = False
            profile.room_inspected_by = None
            profile.eviction_date = None
            profile.save()

            profile.user.is_active = True
            profile.user.save()
            messages.success(request, f"Студент {profile.user.full_name} восстановлен в основную базу.")

        return redirect("eviction_hub")

    # Активные студенты, которых можно отправить на выселение
    active_students = (
        StudentProfile.objects.select_related("user", "room")
        .filter(
            is_evicted=False,
            eviction_in_progress=False,
            approval_status=StudentProfile.ApprovalStatus.APPROVED,
        )
        .order_by("user__last_name", "user__first_name")
    )

    # Поиск и сортировка: Вкладка 1 (Обходные листы)
    q_proc = request.GET.get("q_proc", "").strip()
    sort_proc = request.GET.get("sort_proc", "ready")

    in_progress_qs = StudentProfile.objects.select_related(
        "user", "room", "room_inspected_by"
    ).filter(is_evicted=False, eviction_in_progress=True)

    if q_proc:
        qp_lower = q_proc.lower()
        in_progress = [
            p for p in in_progress_qs
            if qp_lower in f"{p.user.full_name} {p.room.number if p.room else ''} {p.group_number} {p.eviction_reason}".lower()
        ]
    else:
        in_progress = list(in_progress_qs)

    if sort_proc == "name":
        in_progress.sort(key=lambda p: p.user.full_name.lower())
    elif sort_proc == "room":
        in_progress.sort(key=lambda p: (p.room.number if p.room else "9999", p.user.full_name.lower()))
    else:
        # Сначала те, у кого оба пункта выполнены и готовы к выселению
        in_progress.sort(key=lambda p: (not (p.linen_returned and p.room_inspected), p.user.full_name.lower()))

    # Поиск и сортировка: Вкладка 2 (База выселившихся / Архив)
    q = request.GET.get("q", "").strip()
    sort_arch = request.GET.get("sort", "date_desc")

    evicted_qs = StudentProfile.objects.select_related(
        "user", "room_inspected_by"
    ).filter(is_evicted=True)

    if q:
        q_lower = q.lower()
        evicted_list = [
            s for s in evicted_qs
            if q_lower in f"{s.user.full_name} {s.evicted_from_room} {s.group_number} {s.eviction_reason} {s.user.phone}".lower()
        ]
    else:
        evicted_list = list(evicted_qs)

    min_date = date(1900, 1, 1)
    if sort_arch == "date_asc":
        evicted_list.sort(key=lambda s: s.eviction_date or min_date)
    elif sort_arch == "name":
        evicted_list.sort(key=lambda s: s.user.full_name.lower())
    elif sort_arch == "room":
        evicted_list.sort(key=lambda s: (s.evicted_from_room or "9999", s.user.full_name.lower()))
    elif sort_arch == "group":
        evicted_list.sort(key=lambda s: ((s.group_number or "").lower(), s.user.full_name.lower()))
    else:
        evicted_list.sort(key=lambda s: s.eviction_date or min_date, reverse=True)

    active_tab = "archive" if (request.GET.get("tab") == "archive" or q or "sort" in request.GET) else "process"

    return render(
        request,
        "accounts/eviction_hub.html",
        {
            "active_students": active_students,
            "in_progress": in_progress,
            "evicted_list": evicted_list,
            "q": q,
            "sort_arch": sort_arch,
            "q_proc": q_proc,
            "sort_proc": sort_proc,
            "active_tab": active_tab,
        },
    )