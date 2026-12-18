import mimetypes
import os
import secrets
import uuid
from collections import defaultdict
from datetime import date, datetime
from io import StringIO

import openpyxl
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.core.management import call_command
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseForbidden,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date

from community.gateway import send_external_notification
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
from community.views import _check_merch_milestone, get_today_quiz_question
from maintenance.models import LinenRecord, RepairRequest
from schedules.models import DutyEntry, StudentAbsence

from .models import (
    AuditLog,
    DormSettings,
    FireAlarmZone,
    GuestVisit,
    ProfileChangeRequest,
    Room,
    RoomTransferRequest,
    Sector,
    StudentProfile,
    User,
    ViolationAct,
    WatchmanShift,
)
from .services import get_active_residents_by_room, recommend_rooms_for_student
from .utils import log_audit


def _can_view_students_db(user):
    return user.role in {"commandant", "chairman", "secretary"} or user.is_superuser


def _can_review_registrations(user):
    """Заявки на заселение обрабатывают студсовет и администрация, но не студенты и не вахта."""
    return (
        user.role not in {User.Role.STUDENT, User.Role.WATCHMAN}
        or user.is_superuser
    )


def check_username_available(request):
    """AJAX-проверка занятости логина без перезагрузки страницы."""
    username = request.GET.get("username", "").strip()
    if not username:
        return JsonResponse({"available": False, "message": "Введите логин."})
    exists = User.objects.filter(username__iexact=username).exists()
    return JsonResponse(
        {
            "available": not exists,
            "message": "Этот логин уже занят." if exists else "Логин свободен.",
        }
    )


@login_required
def dashboard(request):
    if request.user.role == User.Role.WATCHMAN and not request.user.is_superuser:
        return redirect("watchman_dashboard")
    if request.user.role == User.Role.MANAGER and not request.user.is_superuser:
        return redirect("manager_dashboard")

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
            DutyEntry.objects.filter(
                room=profile.room, date__gte=today, is_completed=False
            )
            .order_by("date")
            .first()
        )

    # Цифровая карта активности (N кружочков-печатей → раздатка)
    merch_progress = None
    if profile:
        dorm_cfg = DormSettings.get_solo()
        target = max(1, dorm_cfg.merch_milestone_step if dorm_cfg else 5)
        attended_cnt = EventAttendance.objects.filter(student=profile).count()
        unclaimed_rewards = MerchReward.objects.filter(
            student=profile, is_claimed=False
        ).count()
        step = attended_cnt % target
        # Если студент только что собрал все N печатей и ещё не забрал подарок — показываем полную карту
        filled_count = (
            target
            if (attended_cnt > 0 and step == 0 and unclaimed_rewards > 0)
            else step
        )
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
            "pending_moderation": ProfileChangeRequest.objects.filter(
                status=ProfileChangeRequest.Status.PENDING
            ).count(),
            "active_evictions": StudentProfile.objects.filter(
                is_evicted=False, eviction_in_progress=True
            ).count(),
            "new_repairs": RepairRequest.objects.filter(
                status=RepairRequest.Status.NEW
            ).count(),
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
            today_ans = QuizAnswer.objects.filter(
                user=request.user, answered_date=today
            ).first()
            daily_quiz = {"question": today_q, "answer": today_ans}

    # Активные опросники на Главной (для всех пользователей)
    active_polls = []
    for poll in DashboardPoll.objects.filter(is_active=True).prefetch_related(
        "options"
    )[:2]:
        user_vote = DashboardPollVote.objects.filter(
            poll=poll, user=request.user
        ).first()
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
        active_polls.append(
            {
                "poll": poll,
                "options": opts,
                "total_votes": total,
                "user_vote": user_vote,
            }
        )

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
            haystack = " ".join(
                [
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
                ]
            ).lower()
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

    paginator = Paginator(students, 50)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "accounts/student_database.html",
        {
            "students": page_obj.object_list,
            "page_obj": page_obj,
            "total_students": paginator.count,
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
        "ID",
        "В папке",
        "ФИО",
        "Комната",
        "Институт",
        "Группа",
        "Курс",
        "Основа",
        "Паспорт",
        "Регион",
        "Дата рождения",
        "Телефон",
        "Заселение",
        "086/у",
        "Дата флюорографии",
        "Оплата",
        "СНИЛС",
        "Дерматолог",
        "Договор",
    ]
    ws.append(headers)

    students = StudentProfile.objects.select_related("user", "room").filter(
        is_evicted=False
    )
    for s in students:
        ws.append(
            [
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
            ]
        )

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = 'attachment; filename="students_db.xlsx"'
    wb.save(response)
    return response


@login_required
def acts_list(request):
    if request.user.role in {"student", "watchman"} and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    can_delete = (
        request.user.role in {"commandant", "chairman"} or request.user.is_superuser
    )

    if request.method == "POST":
        action = request.POST.get("action", "create")

        if action == "delete" and can_delete:
            act_id = (request.POST.get("act_id") or "").strip()
            act_obj = (
                ViolationAct.objects.select_related("student__user")
                .filter(id=int(act_id), is_deleted=False)
                .first()
                if act_id.isdigit()
                else None
            )
            if act_obj:
                act_obj.is_deleted = True
                act_obj.deleted_at = timezone.now()
                act_obj.deleted_by = request.user
                act_obj.save(update_fields=["is_deleted", "deleted_at", "deleted_by"])
                log_audit(
                    request,
                    AuditLog.Category.ACT,
                    "Акт перенесён в корзину",
                    f"{act_obj.student.user.full_name}: {act_obj.reason}",
                )
                messages.info(
                    request, "Акт перенесён в корзину (его можно восстановить)."
                )
            return redirect("acts_list")

        if action == "restore" and can_delete:
            act_id = (request.POST.get("act_id") or "").strip()
            act_obj = (
                ViolationAct.objects.select_related("student__user")
                .filter(id=int(act_id), is_deleted=True)
                .first()
                if act_id.isdigit()
                else None
            )
            if act_obj:
                act_obj.is_deleted = False
                act_obj.deleted_at = None
                act_obj.deleted_by = None
                act_obj.save(update_fields=["is_deleted", "deleted_at", "deleted_by"])
                log_audit(
                    request,
                    AuditLog.Category.ACT,
                    "Акт восстановлен из корзины",
                    f"{act_obj.student.user.full_name}: {act_obj.reason}",
                )
                messages.success(
                    request, f"Акт на {act_obj.student.user.full_name} восстановлен."
                )
            return redirect("/acts/?show_deleted=1")

        if action == "create":
            student_id = (request.POST.get("student_id") or "").strip()
            reason = request.POST.get("reason", "").strip()
            description = request.POST.get("description", "").strip()
            student = (
                StudentProfile.objects.select_related("user")
                .filter(id=int(student_id))
                .first()
                if student_id.isdigit()
                else None
            )
            if student and reason:
                ViolationAct.objects.create(
                    student=student,
                    reason=reason,
                    description=description,
                    issued_by=request.user,
                )
                log_audit(
                    request,
                    AuditLog.Category.ACT,
                    "Оформлен акт о нарушении",
                    f"{student.user.full_name}: {reason}",
                )
                messages.success(
                    request, f"Акт на {student.user.full_name} оформлен (−10 баллов)."
                )
            else:
                messages.error(request, "Выберите студента и укажите причину акта.")
            return redirect("acts_list")

    show_deleted = can_delete and request.GET.get("show_deleted") == "1"
    q = request.GET.get("q", "").strip()
    acts_qs = ViolationAct.objects.select_related(
        "student__user", "student__room", "issued_by", "deleted_by"
    ).filter(is_deleted=show_deleted)

    if q:
        q_lower = q.lower()
        acts = [
            a
            for a in acts_qs
            if q_lower
            in f"{a.student.user.full_name} {a.student.room.number if a.student.room else ''} {a.reason} {a.description}".lower()
        ]
    else:
        acts = list(acts_qs)

    deleted_count = (
        ViolationAct.objects.filter(is_deleted=True).count() if can_delete else 0
    )

    paginator = Paginator(acts, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    students = (
        StudentProfile.objects.select_related("user", "room")
        .filter(
            is_evicted=False, approval_status=StudentProfile.ApprovalStatus.APPROVED
        )
        .order_by("room__number", "user__last_name")
    )

    return render(
        request,
        "accounts/acts_list.html",
        {
            "acts": page_obj.object_list,
            "page_obj": page_obj,
            "students": students,
            "q": q,
            "can_delete": can_delete,
            "show_deleted": show_deleted,
            "deleted_count": deleted_count,
        },
    )

    q = request.GET.get("q", "").strip()
    acts_qs = ViolationAct.objects.select_related(
        "student__user", "student__room", "issued_by"
    ).all()

    if q:
        q_lower = q.lower()
        acts = [
            a
            for a in acts_qs
            if q_lower
            in f"{a.student.user.full_name} {a.student.room.number if a.student.room else ''} {a.reason} {a.description}".lower()
        ]
    else:
        acts = list(acts_qs)

    students = (
        StudentProfile.objects.select_related("user", "room")
        .filter(
            is_evicted=False, approval_status=StudentProfile.ApprovalStatus.APPROVED
        )
        .order_by("room__number", "user__last_name")
    )

    paginator = Paginator(acts, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "accounts/acts_list.html",
        {
            "acts": page_obj.object_list,
            "page_obj": page_obj,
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
        ViolationAct.objects.select_related(
            "student__user", "student__room", "issued_by"
        ),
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
    s = s.removesuffix(".0")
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
                payment = (
                    float(str(row[15]).replace(" ", "").replace(",", "."))
                    if len(row) > 15 and row[15]
                    else 0
                )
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
                "fluorography_until": _parse_excel_date(row[14])
                if len(row) > 14
                else None,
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
            request,
            f"Импорт завершен: добавлено {created_count}, обновлено {updated_count} записей.",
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

        marital_status = request.POST.get(
            "marital_status", StudentProfile.MaritalStatus.SINGLE
        )
        gender = request.POST.get("gender", "").strip()
        group_number = request.POST.get("group_number", "").strip()
        med_086_date = request.POST.get("med_086_date") or None
        fluorography_date = request.POST.get("fluorography_date") or None
        passport_number = request.POST.get("passport_number", "").strip()
        home_address = request.POST.get("home_address", "").strip()

        birth_date = parse_date(request.POST.get("birth_date") or "")
        try:
            dorm_number = int(request.POST.get("dorm_number") or 2)
        except ValueError:
            dorm_number = 2
        try:
            course = int(request.POST.get("course") or 1)
        except ValueError:
            course = 1
        room_id = request.POST.get("room_id") or None
        room = (
            Room.objects.filter(id=int(room_id)).first()
            if (room_id and str(room_id).isdigit())
            else None
        )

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
            with transaction.atomic():
                user = User.objects.create_user(
                    username=username,
                    password=password,
                    last_name=last_name,
                    first_name=first_name,
                    patronymic=patronymic,
                    phone=phone,
                    role=User.Role.STUDENT,
                    is_active=False,
                )

                StudentProfile.objects.create(
                    user=user,
                    room=room,
                    marital_status=marital_status,
                    gender=gender,
                    group_number=group_number,
                    med_086_date=parse_date(med_086_date) if med_086_date else None,
                    fluorography_date=parse_date(fluorography_date)
                    if fluorography_date
                    else None,
                    has_dermatologist=True,
                    birth_date=birth_date,
                    check_in_date=date.today(),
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

            return render(
                request, "accounts/register_done.html", {"full_name": user.full_name}
            )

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
    if not _can_review_registrations(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    if request.method == "POST":
        profile_id = request.POST.get("profile_id")
        action = request.POST.get("action")
        profile = get_object_or_404(
            StudentProfile.objects.select_related("user"), id=profile_id
        )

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
            profile.marital_status = request.POST.get(
                "marital_status", profile.marital_status
            )
            profile.funding_type = request.POST.get(
                "funding_type", profile.funding_type
            )
            profile.birth_date = request.POST.get("birth_date") or None
            profile.passport_number = request.POST.get("passport_number", "").strip()
            profile.snils = request.POST.get("snils", "").strip()
            profile.home_address = request.POST.get("home_address", "").strip()
            profile.med_086_date = request.POST.get("med_086_date") or None
            profile.fluorography_date = request.POST.get("fluorography_date") or None
            profile.contract_number = request.POST.get("contract_number", "").strip()

            try:
                profile.payment_amount = float(
                    str(request.POST.get("payment_amount") or 0).replace(",", ".")
                )
            except ValueError:
                profile.payment_amount = 0

            profile.has_dermatologist = request.POST.get("has_dermatologist") == "on"
            profile.in_folder = request.POST.get("in_folder") == "on"
            profile.approval_status = StudentProfile.ApprovalStatus.APPROVED
            profile.save()

            messages.success(
                request,
                f"Студент {u.full_name} одобрен, добавлен в базу и получил доступ к системе.",
            )

        elif action == "reject":
            profile.approval_status = StudentProfile.ApprovalStatus.REJECTED
            profile.save()
            profile.user.is_active = False
            profile.user.save()
            messages.warning(
                request, f"Заявка студента {profile.user.full_name} отклонена."
            )

        return redirect("pending_registrations")

    q = request.GET.get("q", "").strip()
    sort_by = request.GET.get("sort", "newest")

    pending_qs = StudentProfile.objects.select_related("user", "room").filter(
        approval_status=StudentProfile.ApprovalStatus.PENDING
    )

    if q:
        q_lower = q.lower()
        pending = [
            p
            for p in pending_qs
            if q_lower
            in f"{p.user.full_name} {p.user.username} {p.group_number} {p.user.phone} {p.passport_number} {p.room.number if p.room else ''}".lower()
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
        pending.sort(
            key=lambda p: ((p.group_number or "").lower(), p.user.full_name.lower())
        )
    else:
        pending.sort(key=lambda p: p.id, reverse=True)

    all_rooms_list = list(
        Room.objects.select_related("sector").order_by("floor", "number")
    )
    residents_map = get_active_residents_by_room()
    for p in pending:
        p.recommended_rooms = recommend_rooms_for_student(
            p, rooms=all_rooms_list, residents_map=residents_map, top_n=3
        )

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
            "gender_choices": StudentProfile.Gender.choices,
        },
    )


@login_required
def eviction_hub(request):
    """Управление выселением (обходной лист) и база выселившихся студентов."""
    if request.user.role in {"student", "watchman"} and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    if request.method == "POST":
        action = request.POST.get("action")
        profile_id = request.POST.get("profile_id")
        is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
        profile = get_object_or_404(
            StudentProfile.objects.select_related("user", "room", "room_inspected_by"),
            id=profile_id,
        )

        if action == "start_eviction":
            profile.eviction_in_progress = True
            profile.eviction_reason = (
                request.POST.get("reason", "").strip() or "По собственному желанию"
            )
            profile.save()
            messages.info(
                request, f"Открыт обходной лист на выселение: {profile.user.full_name}."
            )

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
            message_text = (
                f"Сдача постельного белья ({profile.user.full_name}) {status_txt}."
            )
            if is_ajax:
                return JsonResponse(
                    {
                        "ok": True,
                        "linen_returned": profile.linen_returned,
                        "room_inspected": profile.room_inspected,
                        "room_inspected_by": (
                            profile.room_inspected_by.full_name
                            if profile.room_inspected_by
                            else ""
                        ),
                        "ready": profile.linen_returned and profile.room_inspected,
                        "message": message_text,
                    }
                )
            messages.success(request, message_text)

        elif action == "toggle_room":
            if profile.room_inspected:
                profile.room_inspected = False
                profile.room_inspected_by = None
                message_text = (
                    f"Отметка о приёмке комнаты снята ({profile.user.full_name})."
                )
            else:
                profile.room_inspected = True
                profile.room_inspected_by = request.user
                message_text = (
                    f"Комната принята ({profile.user.full_name}). "
                    f"Проверяющий: {request.user.full_name}."
                )
            profile.save()
            if is_ajax:
                return JsonResponse(
                    {
                        "ok": True,
                        "linen_returned": profile.linen_returned,
                        "room_inspected": profile.room_inspected,
                        "room_inspected_by": (
                            profile.room_inspected_by.full_name
                            if profile.room_inspected_by
                            else ""
                        ),
                        "ready": profile.linen_returned and profile.room_inspected,
                        "message": message_text,
                    }
                )
            if profile.room_inspected:
                messages.success(request, message_text)
            else:
                messages.info(request, message_text)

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
                log_audit(
                    request,
                    AuditLog.Category.EVICTION,
                    "Завершено выселение",
                    f"{profile.user.full_name} (бывш. комн. {profile.evicted_from_room})",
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
            messages.success(
                request,
                f"Студент {profile.user.full_name} восстановлен в основную базу.",
            )
            log_audit(
                request,
                AuditLog.Category.EVICTION,
                "Студент восстановлен из архива",
                profile.user.full_name,
            )

        if is_ajax:
            return JsonResponse(
                {"ok": False, "error": "Неизвестное действие."}, status=400
            )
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
            p
            for p in in_progress_qs
            if qp_lower
            in f"{p.user.full_name} {p.room.number if p.room else ''} {p.group_number} {p.eviction_reason}".lower()
        ]
    else:
        in_progress = list(in_progress_qs)

    if sort_proc == "name":
        in_progress.sort(key=lambda p: p.user.full_name.lower())
    elif sort_proc == "room":
        in_progress.sort(
            key=lambda p: (
                p.room.number if p.room else "9999",
                p.user.full_name.lower(),
            )
        )
    else:
        # Сначала те, у кого оба пункта выполнены и готовы к выселению
        in_progress.sort(
            key=lambda p: (
                not (p.linen_returned and p.room_inspected),
                p.user.full_name.lower(),
            )
        )

    # Поиск и сортировка: Вкладка 2 (База выселившихся / Архив)
    q = request.GET.get("q", "").strip()
    sort_arch = request.GET.get("sort", "date_desc")

    evicted_qs = StudentProfile.objects.select_related(
        "user", "room_inspected_by"
    ).filter(is_evicted=True)

    if q:
        q_lower = q.lower()
        evicted_list = [
            s
            for s in evicted_qs
            if q_lower
            in f"{s.user.full_name} {s.evicted_from_room} {s.group_number} {s.eviction_reason} {s.user.phone}".lower()
        ]
    else:
        evicted_list = list(evicted_qs)

    min_date = date(1900, 1, 1)
    if sort_arch == "date_asc":
        evicted_list.sort(key=lambda s: s.eviction_date or min_date)
    elif sort_arch == "name":
        evicted_list.sort(key=lambda s: s.user.full_name.lower())
    elif sort_arch == "room":
        evicted_list.sort(
            key=lambda s: (s.evicted_from_room or "9999", s.user.full_name.lower())
        )
    elif sort_arch == "group":
        evicted_list.sort(
            key=lambda s: ((s.group_number or "").lower(), s.user.full_name.lower())
        )
    else:
        evicted_list.sort(key=lambda s: s.eviction_date or min_date, reverse=True)

    active_tab = (
        "archive"
        if (request.GET.get("tab") == "archive" or q or "sort" in request.GET)
        else "process"
    )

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


STUDENT_DOC_FIELDS = {
    "photo": "Фото 3×4",
    "doc_med_086": "Справка 086/у",
    "doc_payment_receipt": "Чек об оплате",
    "doc_passport": "Паспорт",
    "doc_fluorography": "Флюорография",
    "doc_snils": "СНИЛС",
    "doc_dermatologist": "Справка от дерматолога",
}


@login_required
def student_document_view(request, profile_id, doc_field):
    """Защищённая отдача сканов документов студента с проверкой прав."""
    if doc_field not in STUDENT_DOC_FIELDS:
        raise Http404("Документ не найден.")

    profile = get_object_or_404(
        StudentProfile.objects.select_related("user"), id=profile_id
    )
    is_owner = profile.user_id == request.user.id
    is_allowed_staff = _can_view_students_db(request.user)
    # Фото 3×4 нужно вахте и студсовету для проверки пропусков,
    # остальные сканы — только тем, кто обрабатывает заявки на заселение.
    is_pass_photo_viewer = (
        doc_field == "photo"
        and request.user.role != User.Role.STUDENT
    )
    is_registration_reviewer = (
        profile.approval_status == StudentProfile.ApprovalStatus.PENDING
        and _can_review_registrations(request.user)
    )

    if not (
        is_owner
        or is_allowed_staff
        or is_pass_photo_viewer
        or is_registration_reviewer
    ):
        return HttpResponseForbidden("Доступ к персональным документам ограничен.")

    file_field = getattr(profile, doc_field, None)
    if not file_field:
        raise Http404("Файл не загружен.")

    try:
        file_handle = file_field.open("rb")
    except FileNotFoundError:
        raise Http404("Файл отсутствует на диске.")

    content_type, _ = mimetypes.guess_type(file_field.name)
    return FileResponse(
        file_handle, content_type=content_type or "application/octet-stream"
    )


@login_required
def user_profile(request):
    """Личный профиль: контакты, смена пароля, статус справок и история мероприятий."""
    profile = getattr(request.user, "student_profile", None)
    password_form = PasswordChangeForm(request.user)

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "update_contact":
            request.user.phone = request.POST.get("phone", "").strip()
            request.user.email = request.POST.get("email", "").strip()
            request.user.save(update_fields=["phone", "email"])

            if profile and request.FILES.get("photo"):
                if request.user.role == "student" and not request.user.is_superuser:
                    ProfileChangeRequest.objects.create(
                        student=profile,
                        field_name=ProfileChangeRequest.FieldChoice.PHOTO,
                        new_file=request.FILES["photo"],
                        comment="Обновление фото 3×4 для пропуска",
                    )
                    _notify_moderators_profile_change(request.user, "Фото 3×4")
                    messages.info(
                        request,
                        "Контакты сохранены. Новое фото 3×4 отправлено на проверку администрации.",
                    )
                else:
                    profile.photo = request.FILES["photo"]
                    profile.save()
                    messages.success(request, "Профиль и фото обновлены.")
            else:
                messages.success(request, "Контактные данные обновлены.")
            return redirect("user_profile")

        elif action == "request_doc_change" and profile:
            field_name = request.POST.get("field_name", "")
            uploaded = request.FILES.get("new_file")
            if (
                field_name in dict(ProfileChangeRequest.FieldChoice.choices)
                and uploaded
            ):
                new_d = parse_date(request.POST.get("new_date") or "")
                req_obj = ProfileChangeRequest.objects.create(
                    student=profile,
                    field_name=field_name,
                    new_file=uploaded,
                    new_date=new_d,
                    comment=request.POST.get("comment", "").strip(),
                )
                _notify_moderators_profile_change(
                    request.user, req_obj.get_field_name_display()
                )
                messages.success(
                    request,
                    f"Заявка на обновление «{req_obj.get_field_name_display()}» отправлена на проверку.",
                )
            else:
                messages.error(request, "Выберите тип документа и прикрепите файл.")
            return redirect("user_profile")

        elif action == "change_password":
            password_form = PasswordChangeForm(request.user, request.POST)
            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)
                messages.success(request, "Пароль успешно изменён.")
                return redirect("user_profile")
            else:
                messages.error(
                    request, "Не удалось сменить пароль. Проверьте поля ниже."
                )

        elif action == "vk_generate_code":
            code = f"DAS-{secrets.token_hex(3).upper()}"
            request.user.vk_link_code = code
            request.user.save(update_fields=["vk_link_code"])
            messages.info(
                request,
                f"Код привязки создан: {code}. Отправьте его боту сообщества ВКонтакте.",
            )
            return redirect("user_profile")

        elif action == "vk_test":
            ok = send_external_notification(
                request.user,
                "Тестовое уведомление",
                "Привязка ВКонтакте работает! Сюда будут приходить вызовы в студсовет, напоминания о дежурствах и анонсы.",
                category="info",
            )
            if ok:
                messages.success(
                    request, "Тестовое сообщение отправлено вам ВКонтакте!"
                )
            else:
                messages.error(
                    request,
                    "Не удалось отправить сообщение. Проверьте VK_BOT_TOKEN в .env и разрешите сообщения от сообщества.",
                )
            return redirect("user_profile")

        elif action == "vk_unlink":
            request.user.vk_id = None
            request.user.vk_link_code = ""
            request.user.save(update_fields=["vk_id", "vk_link_code"])
            messages.info(request, "ВКонтакте отвязан от вашего профиля.")
            return redirect("user_profile")

        elif action == "vk_prefs":
            request.user.notify_vk_enabled = (
                request.POST.get("notify_vk_enabled") == "on"
            )
            if (
                request.user.role in {"chairman", "commandant"}
                or request.user.is_superuser
            ):
                request.user.notify_audit_alerts = (
                    request.POST.get("notify_audit_alerts") == "on"
                )
            request.user.save(
                update_fields=["notify_vk_enabled", "notify_audit_alerts"]
            )
            messages.success(request, "Настройки уведомлений ВКонтакте сохранены.")
            return redirect("user_profile")

        elif action == "add_absence" and profile:
            s_date = parse_date(request.POST.get("start_date") or "")
            e_date = parse_date(request.POST.get("end_date") or "")
            reason = request.POST.get("reason", "").strip() or "Отъезд домой"
            if not s_date or not e_date or e_date < s_date:
                messages.error(
                    request,
                    "Проверьте даты отъезда: дата возвращения не может быть раньше даты отъезда.",
                )
            else:
                StudentAbsence.objects.create(
                    student=profile,
                    start_date=s_date,
                    end_date=e_date,
                    reason=reason,
                )
                messages.success(
                    request,
                    f"Отъезд с {s_date:%d.%m.%Y} по {e_date:%d.%m.%Y} сохранён и будет учтён в графике дежурств.",
                )
            return redirect("user_profile")

        elif action == "delete_absence" and profile:
            StudentAbsence.objects.filter(
                id=request.POST.get("absence_id"), student=profile
            ).delete()
            messages.info(request, "Запись об отъезде удалена.")
            return redirect("user_profile")

    # Статус флюорографии
    fluro_status = "missing"
    fluro_days_left = None
    if profile and profile.fluorography_until:
        fluro_days_left = (profile.fluorography_until - date.today()).days
        if fluro_days_left < 0:
            fluro_status = "expired"
        elif fluro_days_left <= 30:
            fluro_status = "soon"
        else:
            fluro_status = "ok"

    # Список загруженных документов студента (через защищённые ссылки)
    user_docs = []
    if profile:
        for field_name, label in STUDENT_DOC_FIELDS.items():
            if getattr(profile, field_name, None):
                user_docs.append({"field": field_name, "label": label})

    # История посещённых мероприятий
    attendances = []
    if profile:
        attendances = (
            EventAttendance.objects.filter(student=profile)
            .select_related("event")
            .order_by("-event__date", "-marked_at")
        )

    absences = []
    if profile:
        absences = StudentAbsence.objects.filter(student=profile)[:10]

    return render(
        request,
        "accounts/profile.html",
        {
            "profile": profile,
            "password_form": password_form,
            "fluro_status": fluro_status,
            "fluro_days_left": fluro_days_left,
            "user_docs": user_docs,
            "attendances": attendances,
            "vk_group_url": getattr(
                settings, "VK_GROUP_URL", "https://vk.com/das2_knrtu___holidaycame"
            ),
            "qr_pass_url": request.build_absolute_uri(
                reverse("student_qr_pass", args=[profile.id])
            )
            if profile
            else "",
            "absences": absences,
            "pending_changes": ProfileChangeRequest.objects.filter(student=profile)[:6]
            if profile
            else [],
            "change_field_choices": ProfileChangeRequest.FieldChoice.choices,
        },
    )


@login_required
def student_edit(request, profile_id):
    """Полное редактирование карточки студента комендантом / председателем / секретарём без Админки."""
    if not _can_view_students_db(request.user):
        return HttpResponseForbidden("Доступ запрещён.")

    profile = get_object_or_404(
        StudentProfile.objects.select_related("user", "room"), id=profile_id
    )
    u = profile.user

    if request.method == "POST":
        u.last_name = request.POST.get("last_name", u.last_name).strip()
        u.first_name = request.POST.get("first_name", u.first_name).strip()
        u.patronymic = request.POST.get("patronymic", "").strip()
        u.phone = request.POST.get("phone", "").strip()
        u.email = request.POST.get("email", "").strip()
        u.save(
            update_fields=["last_name", "first_name", "patronymic", "phone", "email"]
        )

        room_id = request.POST.get("room_id") or None
        profile.room = Room.objects.filter(id=room_id).first() if room_id else None
        profile.institute = request.POST.get("institute", "").strip()
        profile.group_number = request.POST.get("group_number", "").strip()
        profile.course = int(request.POST.get("course") or 1)
        profile.funding_type = request.POST.get("funding_type", profile.funding_type)
        profile.passport_number = request.POST.get("passport_number", "").strip()
        profile.snils = request.POST.get("snils", "").strip()
        profile.origin = request.POST.get("origin", "").strip()
        profile.home_address = request.POST.get("home_address", "").strip()
        profile.birth_date = request.POST.get("birth_date") or None
        profile.contract_number = request.POST.get("contract_number", "").strip()
        profile.med_086_date = request.POST.get("med_086_date") or None
        profile.fluorography_date = request.POST.get("fluorography_date") or None
        profile.has_dermatologist = request.POST.get("has_dermatologist") == "on"
        profile.in_folder = request.POST.get("in_folder") == "on"
        profile.pass_valid_until = request.POST.get("pass_valid_until") or None

        try:
            profile.payment_amount = float(
                str(request.POST.get("payment_amount") or 0).replace(",", ".")
            )
        except ValueError:
            pass

        if request.FILES.get("photo"):
            profile.photo = request.FILES["photo"]

        profile.save()
        log_audit(
            request,
            AuditLog.Category.STUDENT,
            "Отредактирована карточка студента",
            f"{u.full_name} (ID #{profile.id})",
        )
        messages.success(request, f"Карточка студента {u.full_name} сохранена.")
        return redirect("student_database")

    return render(
        request,
        "accounts/student_edit.html",
        {
            "profile": profile,
            "rooms": Room.objects.all().order_by("number"),
            "funding_choices": StudentProfile.FundingType.choices,
        },
    )


IMPORT_FIELD_SPECS = [
    (
        "full_name",
        "ФИО (одной колонкой) *",
        ["фио", "фамилия имя", "студент", "проживающий"],
    ),
    ("room", "Номер комнаты", ["комн", "к.", "помещ"]),
    ("institute", "Институт / Факультет", ["инстит", "факульт"]),
    ("group_number", "Группа", ["групп"]),
    ("course", "Курс", ["курс"]),
    ("phone", "Телефон", ["телеф", "тел", "моб"]),
    ("email", "Email", ["email", "почт", "mail"]),
    ("passport_number", "Паспорт", ["паспорт"]),
    ("snils", "СНИЛС", ["снилс"]),
    ("origin", "Регион / страна", ["регион", "город", "откуда", "стран"]),
    ("birth_date", "Дата рождения", ["рожд"]),
    ("contract_number", "Номер договора", ["договор"]),
    ("med_086_date", "Дата справки 086/у", ["086", "медсправ"]),
    ("fluorography_date", "Дата флюорографии", ["флюор", "флюр"]),
    ("payment_amount", "Оплата (руб.)", ["оплат", "сумм"]),
    ("in_folder", "В папке (да/нет)", ["папк"]),
]


def _wizard_parse_date(val):
    if not val:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


@login_required
def download_import_template(request):
    """Скачивание чистого универсального шаблона Excel для любого ДАС."""
    if not _can_view_students_db(request.user):
        return HttpResponseForbidden("Доступ запрещён.")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Шаблон базы"
    ws.append([label.replace(" *", "") for _, label, _ in IMPORT_FIELD_SPECS])
    ws.append(
        [
            "Иванов Иван Иванович",
            "305",
            "ИУАИТ",
            "4121-21",
            2,
            "+7 999 123-45-67",
            "ivanov@mail.ru",
            "9218 123456",
            "123-456-789 00",
            "Республика Татарстан",
            "15.05.2005",
            "Д-2026/101",
            "20.08.2026",
            "25.08.2026",
            8500,
            "да",
        ]
    )

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = 'attachment; filename="shablon_bazy_DAS.xlsx"'
    wb.save(response)
    return response


@login_required
def import_students_wizard(request):
    """Двухшаговый универсальный импорт Excel с сопоставлением колонок для любых ДАС."""
    if not _can_view_students_db(request.user):
        return HttpResponseForbidden("Доступ запрещён.")

    tmp_dir = os.path.join(settings.MEDIA_ROOT, "tmp_imports")
    os.makedirs(tmp_dir, exist_ok=True)

    # Шаг 2: импорт по выбранному сопоставлению колонок
    if request.method == "POST" and request.POST.get("step") == "confirm":
        token = os.path.basename(request.POST.get("file_token", ""))
        tmp_path = os.path.join(tmp_dir, token)
        if not token or not os.path.exists(tmp_path):
            messages.error(request, "Временный файл не найден. Загрузите Excel заново.")
            return redirect("import_students_wizard")

        col_map = {}
        for key, _, _ in IMPORT_FIELD_SPECS:
            raw_idx = request.POST.get(f"map_{key}", "")
            if raw_idx.isdigit():
                col_map[key] = int(raw_idx)

        if "full_name" not in col_map:
            messages.error(request, "Обязательно укажите колонку с ФИО.")
            return redirect("import_students_wizard")

        wb = openpyxl.load_workbook(tmp_path, data_only=True)
        ws = wb.active
        created_cnt, updated_cnt = 0, 0

        for row in ws.iter_rows(min_row=2, values_only=True):

            def get_val(k, row=row):
                idx = col_map.get(k)
                return row[idx] if (idx is not None and idx < len(row)) else None

            raw_fio = str(get_val("full_name") or "").strip()
            if not raw_fio:
                continue

            parts = raw_fio.split()
            last_name = parts[0]
            first_name = parts[1] if len(parts) > 1 else ""
            patronymic = " ".join(parts[2:]) if len(parts) > 2 else ""

            # Ищем комнату
            room = None
            raw_room = _clean_room_number(get_val("room"))
            if raw_room:
                floor = int(raw_room[0]) if raw_room[0].isdigit() else 1
                room, _ = Room.objects.get_or_create(
                    number=raw_room, defaults={"floor": floor, "capacity": 3}
                )

            # Ищем существующего студента по ФИО или создаём нового
            existing = (
                StudentProfile.objects.select_related("user")
                .filter(
                    user__last_name__iexact=last_name,
                    user__first_name__iexact=first_name,
                )
                .first()
            )

            if existing:
                profile = existing
                u = existing.user
                updated_cnt += 1
            else:
                base_login = f"st_{uuid.uuid4().hex[:8]}"
                u = User.objects.create_user(
                    username=base_login,
                    password="12345",
                    last_name=last_name,
                    first_name=first_name,
                    patronymic=patronymic,
                    role=User.Role.STUDENT,
                )
                profile = StudentProfile(
                    user=u, approval_status=StudentProfile.ApprovalStatus.APPROVED
                )
                created_cnt += 1

            if get_val("phone"):
                u.phone = str(get_val("phone")).strip()
            if get_val("email"):
                u.email = str(get_val("email")).strip()
            u.save()

            if room:
                profile.room = room
            if get_val("institute"):
                profile.institute = str(get_val("institute")).strip()
            if get_val("group_number"):
                profile.group_number = str(get_val("group_number")).strip()
            if get_val("course"):
                try:
                    profile.course = int(float(get_val("course")))
                except (ValueError, TypeError):
                    pass
            if get_val("passport_number"):
                profile.passport_number = str(get_val("passport_number")).strip()
            if get_val("snils"):
                profile.snils = str(get_val("snils")).strip()
            if get_val("origin"):
                profile.origin = str(get_val("origin")).strip()
            if get_val("contract_number"):
                profile.contract_number = str(get_val("contract_number")).strip()
            if get_val("birth_date"):
                profile.birth_date = _wizard_parse_date(get_val("birth_date"))
            if get_val("med_086_date"):
                profile.med_086_date = _wizard_parse_date(get_val("med_086_date"))
            if get_val("fluorography_date"):
                profile.fluorography_date = _wizard_parse_date(
                    get_val("fluorography_date")
                )
            if get_val("payment_amount") is not None:
                try:
                    profile.payment_amount = float(
                        str(get_val("payment_amount"))
                        .replace(",", ".")
                        .replace(" ", "")
                    )
                except ValueError:
                    pass
            if get_val("in_folder") is not None:
                profile.in_folder = str(get_val("in_folder")).strip().lower() in {
                    "да",
                    "yes",
                    "1",
                    "true",
                    "+",
                }

            profile.save()

        try:
            os.remove(tmp_path)
        except OSError:
            pass

        messages.success(
            request,
            f"Универсальный импорт завершён! Добавлено новых: {created_cnt}, обновлено: {updated_cnt}.",
        )
        return redirect("student_database")

    # Шаг 1: загрузка файла и автоопределение колонок
    if request.method == "POST" and request.FILES.get("excel_file"):
        token = f"{uuid.uuid4().hex}.xlsx"
        tmp_path = os.path.join(tmp_dir, token)
        with open(tmp_path, "wb+") as dest:
            dest.writelines(request.FILES["excel_file"].chunks())

        wb = openpyxl.load_workbook(tmp_path, data_only=True)
        ws = wb.active
        header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), ())
        headers = [
            {"idx": i, "title": str(h).strip() if h is not None else f"Столбец {i + 1}"}
            for i, h in enumerate(header_row)
        ]

        # Автоподбор колонок по ключевым словам
        field_rows = []
        for key, label, keywords in IMPORT_FIELD_SPECS:
            guessed = None
            for h in headers:
                h_low = h["title"].lower()
                if any(kw in h_low for kw in keywords):
                    guessed = h["idx"]
                    break
            field_rows.append({"key": key, "label": label, "guessed": guessed})

        preview_rows = list(ws.iter_rows(min_row=2, max_row=4, values_only=True))
        return render(
            request,
            "accounts/import_wizard.html",
            {
                "step": "map",
                "file_token": token,
                "headers": headers,
                "field_rows": field_rows,
                "preview_rows": preview_rows,
            },
        )

    return render(request, "accounts/import_wizard.html", {"step": "upload"})


@login_required
def rooms_chessboard(request):
    """Интерактивная шахматка расселения по этажам и комнатам."""
    if request.user.role in {"student", "watchman"} and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    can_edit_students = _can_view_students_db(request.user)
    if request.method == "POST" and can_edit_students:
        action = request.POST.get("action")
        if action == "update_capacity":
            room = get_object_or_404(Room, id=request.POST.get("room_id"))
            try:
                new_cap = max(1, min(12, int(request.POST.get("capacity") or 3)))
                room.capacity = new_cap
                room.save(update_fields=["capacity"])
                messages.success(
                    request,
                    f"Вместимость комнаты {room.number} изменена на {new_cap} мест.",
                )
            except ValueError:
                pass
        elif action == "sync_capacities":
            res_map = get_active_residents_by_room()
            updated = 0
            for r in Room.objects.all():
                occ = len(res_map.get(r.id, []))
                if occ > r.capacity:
                    r.capacity = occ
                    r.save(update_fields=["capacity"])
                    updated += 1
            messages.success(
                request,
                f"Синхронизация завершена: обновлена вместимость у {updated} комнат.",
            )
        return redirect(request.get_full_path())
    selected_sector = request.GET.get("sector", "")
    status_filter = request.GET.get("status", "all")

    rooms_qs = Room.objects.select_related("sector").order_by("floor", "number")
    if selected_sector.isdigit():
        rooms_qs = rooms_qs.filter(sector_id=int(selected_sector))

    residents_map = get_active_residents_by_room()
    today = date.today()

    floors_map = defaultdict(list)
    rooms_json = {}

    total_rooms = 0
    total_capacity = 0
    total_occupied = 0
    issue_rooms_cnt = 0

    for room in rooms_qs:
        residents = residents_map.get(room.id, [])
        occupied = len(residents)
        free_beds = max(0, room.capacity - occupied)

        room_has_issue = False
        res_payload = []
        for s in residents:
            fluro_expired = not s.fluorography_until or s.fluorography_until < today
            med_missing = not s.med_086_date
            has_debt = (s.payment_amount or 0) <= 0
            s_issue = fluro_expired or med_missing or has_debt
            if s_issue:
                room_has_issue = True

            issues_list = []
            if has_debt:
                issues_list.append("нет оплаты")
            if med_missing:
                issues_list.append("нет 086/у")
            if fluro_expired:
                issues_list.append("просрочена флюорография")

            res_payload.append(
                {
                    "id": s.id,
                    "name": s.user.full_name,
                    "group": s.group_number or "—",
                    "course": s.course,
                    "institute": s.institute or "—",
                    "phone": s.user.phone or "—",
                    "has_issue": s_issue,
                    "issues": ", ".join(issues_list),
                }
            )

        total_rooms += 1
        total_capacity += room.capacity
        total_occupied += occupied
        if room_has_issue:
            issue_rooms_cnt += 1

        if room_has_issue:
            status_code = "issue"
        elif free_beds > 0:
            status_code = "free"
        else:
            status_code = "full"

        # Применяем фильтр статуса
        if status_filter == "free" and free_beds <= 0:
            continue
        if status_filter == "full" and free_beds > 0:
            continue
        if status_filter == "issue" and not room_has_issue:
            continue

        room_item = {
            "room": room,
            "occupied": occupied,
            "free_beds": free_beds,
            "status_code": status_code,
            "has_issue": room_has_issue,
        }
        floors_map[room.floor].append(room_item)

        rooms_json[str(room.id)] = {
            "number": room.number,
            "floor": room.floor,
            "sector": room.sector.name if room.sector else "Без участка",
            "capacity": room.capacity,
            "occupied": occupied,
            "free_beds": free_beds,
            "residents": res_payload,
        }

    floors = sorted(floors_map.items(), key=lambda x: x[0])

    return render(
        request,
        "accounts/rooms_chessboard.html",
        {
            "floors": floors,
            "rooms_json": rooms_json,
            "sectors": Sector.objects.all(),
            "selected_sector": selected_sector,
            "status_filter": status_filter,
            "can_edit_students": can_edit_students,
            "stats": {
                "total_rooms": total_rooms,
                "total_capacity": total_capacity,
                "total_occupied": total_occupied,
                "total_free": max(0, total_capacity - total_occupied),
                "issue_rooms": issue_rooms_cnt,
            },
        },
    )


@login_required
def audit_log_view(request):
    """Журнал аудита критичных действий, восстановление удалённых актов и бэкап БД."""
    if (
        request.user.role not in {"commandant", "chairman"}
        and not request.user.is_superuser
    ):
        return HttpResponseForbidden(
            "Доступ к журналу аудита только для коменданта, председателя и администратора."
        )

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "restore_act":
            act_id = (request.POST.get("act_id") or "").strip()
            act_obj = (
                ViolationAct.objects.select_related("student__user")
                .filter(id=int(act_id), is_deleted=True)
                .first()
                if act_id.isdigit()
                else None
            )
            if act_obj:
                act_obj.is_deleted = False
                act_obj.deleted_at = None
                act_obj.deleted_by = None
                act_obj.save(update_fields=["is_deleted", "deleted_at", "deleted_by"])
                log_audit(
                    request,
                    AuditLog.Category.ACT,
                    "Акт восстановлен из аудита",
                    f"{act_obj.student.user.full_name}: {act_obj.reason}",
                )
                messages.success(
                    request, f"Акт на {act_obj.student.user.full_name} восстановлен."
                )
            return redirect("audit_log")

        elif action == "clear_error_log" and request.user.is_superuser:
            err_file = settings.BASE_DIR / "logs" / "errors.log"
            if err_file.exists():
                err_file.write_text("", encoding="utf-8")
                messages.info(request, "Лог ошибок очищен.")
            return redirect("audit_log")

    q = request.GET.get("q", "").strip()
    cat = request.GET.get("category", "").strip()

    logs_qs = AuditLog.objects.select_related("actor").all()
    if cat in dict(AuditLog.Category.choices):
        logs_qs = logs_qs.filter(category=cat)

    if q:
        q_low = q.lower()
        logs_list = [
            item
            for item in logs_qs
            if q_low
            in f"{item.action} {item.details} {item.actor.full_name if item.actor else ''}".lower()
        ]
    else:
        logs_list = list(logs_qs)

    deleted_acts = (
        ViolationAct.objects.select_related(
            "student__user", "student__room", "deleted_by"
        )
        .filter(is_deleted=True)
        .order_by("-deleted_at")
    )

    paginator = Paginator(logs_list, 30)
    page_obj = paginator.get_page(request.GET.get("page"))

    error_log_tail = ""
    if request.user.is_superuser:
        err_file = settings.BASE_DIR / "logs" / "errors.log"
        if err_file.exists():
            lines = err_file.read_text(encoding="utf-8", errors="replace").splitlines()
            error_log_tail = "\n".join(lines[-80:])

    return render(
        request,
        "accounts/audit_log.html",
        {
            "page_obj": page_obj,
            "logs": page_obj.object_list,
            "deleted_acts": deleted_acts,
            "categories": AuditLog.Category.choices,
            "selected_category": cat,
            "q": q,
            "can_backup": request.user.role == "commandant"
            or request.user.is_superuser,
            "error_log_tail": error_log_tail,
        },
    )


@login_required
def download_db_backup(request):
    """Скачивание резервной копии базы данных (только комендант и суперпользователь)."""
    if request.user.role != "commandant" and not request.user.is_superuser:
        return HttpResponseForbidden(
            "Скачивать бэкап могут только комендант и администратор."
        )

    stamp = date.today().strftime("%Y-%m-%d")
    db_cfg = settings.DATABASES["default"]

    log_audit(
        request,
        AuditLog.Category.SYSTEM,
        "Скачивание резервной копии БД",
        f"Движок: {db_cfg['ENGINE']}",
    )

    if "sqlite3" in db_cfg["ENGINE"]:
        db_path = str(db_cfg["NAME"])
        if os.path.exists(db_path):
            return FileResponse(
                open(db_path, "rb"),
                as_attachment=True,
                filename=f"das_backup_{stamp}.sqlite3",
            )

    # Универсальный JSON-бэкап (если используется PostgreSQL)
    buf = StringIO()
    call_command(
        "dumpdata", exclude=["contenttypes", "auth.permission"], indent=2, stdout=buf
    )
    response = HttpResponse(
        buf.getvalue(), content_type="application/json; charset=utf-8"
    )
    response["Content-Disposition"] = f'attachment; filename="das_backup_{stamp}.json"'
    return response


@login_required
def transfer_list(request):
    """Заявки на переселение и обмен комнатами."""
    profile = getattr(request.user, "student_profile", None)
    can_manage = (
        request.user.role in {"commandant", "chairman"} or request.user.is_superuser
    )

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "create" and profile:
            reason = request.POST.get("reason", "").strip()
            desired_id = request.POST.get("desired_room_id") or None
            desired_room = (
                Room.objects.filter(id=desired_id).first() if desired_id else None
            )
            if not reason:
                messages.error(request, "Укажите причину переселения.")
            elif RoomTransferRequest.objects.filter(
                student=profile, status=RoomTransferRequest.Status.PENDING
            ).exists():
                messages.warning(
                    request, "У вас уже есть активная заявка на рассмотрении."
                )
            else:
                RoomTransferRequest.objects.create(
                    student=profile,
                    from_room=profile.room,
                    desired_room=desired_room,
                    reason=reason,
                )
                messages.success(
                    request, "Заявка на переселение отправлена администрации."
                )
            return redirect("transfer_list")

        elif action in {"approve", "reject"} and can_manage:
            tr = get_object_or_404(
                RoomTransferRequest.objects.select_related(
                    "student__user", "from_room", "desired_room"
                ),
                id=request.POST.get("transfer_id"),
            )
            comment = request.POST.get("decision_comment", "").strip()

            if action == "approve":
                target_id = request.POST.get("assigned_room_id") or (
                    tr.desired_room_id or ""
                )
                target_room = (
                    Room.objects.filter(id=target_id).first() if target_id else None
                )
                if not target_room:
                    messages.error(request, "Выберите комнату для переселения.")
                    return redirect("transfer_list")

                old_num = tr.student.room.number if tr.student.room else "—"
                tr.from_room = tr.student.room
                tr.assigned_room = target_room
                tr.status = RoomTransferRequest.Status.APPROVED
                tr.decision_comment = comment
                tr.reviewed_by = request.user
                tr.reviewed_at = timezone.now()
                tr.save()

                tr.student.room = target_room
                tr.student.save(update_fields=["room"])

                log_audit(
                    request,
                    AuditLog.Category.STUDENT,
                    "Одобрено переселение",
                    f"{tr.student.user.full_name}: комн. {old_num} → комн. {target_room.number}",
                )
                title = f"Переселение одобрено (комн. {target_room.number})"
                msg = f"Ваша заявка одобрена! Новая комната: {target_room.number}." + (
                    f" Комментарий: {comment}" if comment else ""
                )
                Notification.objects.create(
                    recipient=tr.student.user,
                    sender=request.user,
                    title=title,
                    message=msg,
                )
                send_external_notification(tr.student.user, title, msg, category="info")
                messages.success(
                    request,
                    f"{tr.student.user.full_name} переведён(а) в комнату {target_room.number}.",
                )

            elif action == "reject":
                tr.status = RoomTransferRequest.Status.REJECTED
                tr.decision_comment = comment
                tr.reviewed_by = request.user
                tr.reviewed_at = timezone.now()
                tr.save()

                title = "Заявка на переселение отклонена"
                msg = "Администрация отклонила заявку на переселение." + (
                    f" Причина: {comment}" if comment else ""
                )
                Notification.objects.create(
                    recipient=tr.student.user,
                    sender=request.user,
                    title=title,
                    message=msg,
                )
                send_external_notification(tr.student.user, title, msg, category="info")
                messages.info(
                    request, f"Заявка студента {tr.student.user.full_name} отклонена."
                )

            return redirect("transfer_list")

    residents_map = get_active_residents_by_room()
    rooms_info = []
    for r in Room.objects.select_related("sector").order_by("floor", "number"):
        occ = len(residents_map.get(r.id, []))
        rooms_info.append(
            {"room": r, "occupied": occ, "free": max(0, r.capacity - occ)}
        )

    if can_manage:
        transfers = RoomTransferRequest.objects.select_related(
            "student__user", "from_room", "desired_room", "assigned_room", "reviewed_by"
        ).all()
    elif profile:
        transfers = RoomTransferRequest.objects.select_related(
            "from_room", "desired_room", "assigned_room", "reviewed_by"
        ).filter(student=profile)
    else:
        transfers = []

    return render(
        request,
        "accounts/transfer_list.html",
        {
            "transfers": transfers,
            "rooms_info": rooms_info,
            "can_manage": can_manage,
            "profile": profile,
        },
    )


@login_required
def student_qr_pass(request, profile_id):
    """Персональный QR-пропуск студента с быстрыми действиями для актива и администрации."""
    profile = get_object_or_404(
        StudentProfile.objects.select_related("user", "room__sector"), id=profile_id
    )
    is_owner = profile.user_id == request.user.id
    is_staff_role = request.user.role != "student" or request.user.is_superuser

    if not (is_owner or is_staff_role):
        return HttpResponseForbidden(
            "Просматривать чужой QR-пропуск могут только студсовет и администрация."
        )

    can_linen = (
        request.user.role in {"commandant", "manager"} or request.user.is_superuser
    )
    can_edit_student = _can_view_students_db(request.user)

    if request.method == "POST" and is_staff_role:
        action = request.POST.get("action")

        if action == "quick_event":
            ev = Event.objects.filter(id=request.POST.get("event_id")).first()
            if ev:
                _, created = EventAttendance.objects.get_or_create(
                    event=ev,
                    student=profile,
                    defaults={
                        "points_awarded": ev.points,
                        "marked_by": request.user,
                        "via_qr": True,
                    },
                )
                if created:
                    _check_merch_milestone(profile, actor=request.user)
                    messages.success(
                        request, f"Явка отмечена: {ev.title} (+{ev.points} б.)."
                    )
                else:
                    messages.info(
                        request, f"Студент уже отмечен на мероприятии «{ev.title}»."
                    )

        elif action == "quick_linen" and can_linen:
            sets = max(1, int(request.POST.get("sets_count") or 1))
            LinenRecord.objects.create(
                student=profile, sets_count=sets, issued_by=request.user
            )
            messages.success(request, f"Выдано комплектов белья: {sets} шт.")

        elif action == "quick_act":
            reason = request.POST.get("reason", "").strip()
            if reason:
                ViolationAct.objects.create(
                    student=profile, reason=reason, issued_by=request.user
                )
                log_audit(
                    request,
                    AuditLog.Category.ACT,
                    "Оформлен акт по QR-пропуску",
                    f"{profile.user.full_name}: {reason}",
                )
                messages.warning(
                    request, f"Оформлен акт о нарушении: {reason} (−10 баллов)."
                )

        return redirect("student_qr_pass", profile_id=profile.id)

    today = date.today()
    fluro_ok = bool(profile.fluorography_until and profile.fluorography_until >= today)
    recent_events = Event.objects.all().order_by("-date")[:10]
    active_linen = LinenRecord.objects.filter(
        student=profile, is_returned=False
    ).count()
    acts_count = ViolationAct.objects.filter(student=profile, is_deleted=False).count()

    return render(
        request,
        "accounts/student_qr_pass.html",
        {
            "profile": profile,
            "is_staff_role": is_staff_role,
            "is_council_or_admin": request.user.role not in {"student", "watchman"}
            or request.user.is_superuser,
            "qr_pass_url": request.build_absolute_uri(
                reverse("student_qr_pass", args=[profile.id])
            ),
            "can_linen": can_linen,
            "can_edit_student": can_edit_student,
            "fluro_ok": fluro_ok,
            "recent_events": recent_events,
            "active_linen": active_linen,
            "acts_count": acts_count,
        },
    )


@login_required
def guest_log(request):
    """Электронный журнал гостей (заявки студентов + вахта на сегодня)."""
    profile = getattr(request.user, "student_profile", None)
    can_approve = (
        request.user.role in {"commandant", "chairman", "elder", "secretary", "manager"}
        or request.user.is_superuser
    )
    can_watch = can_approve or request.user.role == "watchman"
    can_manage = can_watch

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "create" and profile:
            guest_name = request.POST.get("guest_name", "").strip()
            visit_date = request.POST.get("visit_date") or None
            if guest_name and visit_date:
                GuestVisit.objects.create(
                    host=profile,
                    guest_name=guest_name,
                    guest_doc=request.POST.get("guest_doc", "").strip(),
                    visit_date=visit_date,
                    time_from=request.POST.get("time_from") or None,
                    time_to=request.POST.get("time_to") or None,
                    purpose=request.POST.get("purpose", "").strip(),
                )
                messages.success(
                    request,
                    f"Заявка на гостя «{guest_name}» отправлена на согласование.",
                )
            return redirect("guest_log")

        elif action == "cancel" and profile:
            GuestVisit.objects.filter(
                id=request.POST.get("visit_id"),
                host=profile,
                status=GuestVisit.Status.PENDING,
            ).delete()
            messages.info(request, "Заявка на визит отменена.")
            return redirect("guest_log")

        elif can_manage:
            visit = get_object_or_404(
                GuestVisit.objects.select_related("host__user"),
                id=request.POST.get("visit_id"),
            )
            if action == "approve" and can_approve:
                visit.status = GuestVisit.Status.APPROVED
                visit.approved_by = request.user
                visit.save(update_fields=["status", "approved_by"])
                messages.success(request, f"Визит гостя «{visit.guest_name}» разрешён.")
            elif action == "reject" and can_approve:
                visit.status = GuestVisit.Status.REJECTED
                visit.approved_by = request.user
                visit.save(update_fields=["status", "approved_by"])
                messages.warning(request, f"Визит гостя «{visit.guest_name}» отклонён.")
            elif action == "mark_arrived":
                visit.arrived_at = timezone.now()
                visit.save(update_fields=["arrived_at"])
                messages.info(request, f"Отмечен приход гостя: {visit.guest_name}.")
            elif action == "mark_left":
                visit.left_at = timezone.now()
                visit.save(update_fields=["left_at"])
                messages.info(request, f"Отмечен уход гостя: {visit.guest_name}.")
            return redirect("guest_log")

    today = date.today()
    today_approved = (
        GuestVisit.objects.select_related("host__user", "host__room")
        .filter(visit_date=today, status=GuestVisit.Status.APPROVED)
        .order_by("time_from", "guest_name")
        if can_manage
        else []
    )

    if can_manage:
        visits = GuestVisit.objects.select_related(
            "host__user", "host__room", "approved_by"
        ).all()[:100]
    elif profile:
        visits = GuestVisit.objects.select_related("approved_by").filter(host=profile)[
            :50
        ]
    else:
        visits = []

    return render(
        request,
        "accounts/guest_log.html",
        {
            "visits": visits,
            "today_approved": today_approved,
            "can_manage": can_manage,
            "profile": profile,
            "today": today,
            "can_approve": can_approve,
        },
    )


def _notify_moderators_profile_change(student_user, doc_label):
    """Уведомляет модераторов о новой заявке на смену фото/документа."""

    moderators = (
        User.objects.filter(is_active=True)
        .filter(
            Q(
                role__in=[
                    User.Role.COMMANDANT,
                    User.Role.CHAIRMAN,
                    User.Role.SECRETARY,
                ]
            )
            | Q(is_superuser=True)
        )
        .exclude(id=student_user.id)
        .distinct()
    )
    title = f"Заявка на смену документа: {doc_label}"
    msg = (
        f"Студент {student_user.full_name} загрузил новый файл ({doc_label}). "
        "Проверьте в разделе «Модерация фото и доков»."
    )
    for mod in moderators:
        Notification.objects.create(
            recipient=mod,
            sender=student_user,
            category=Notification.Category.INFO,
            title=title,
            message=msg,
        )
        send_external_notification(mod, title, msg, category="info")


@login_required
def my_digital_pass(request):
    """Быстрый переход в 1 клик к своему электронному пропуску."""
    profile = getattr(request.user, "student_profile", None)
    if not profile:
        messages.info(request, "У вашего аккаунта нет карточки проживающего.")
        return redirect("user_profile")
    return redirect("student_qr_pass", profile_id=profile.id)


@login_required
def guest_qr_pass(request, visit_id, token):
    """Временный QR-пропуск гостя с проверкой даты/времени и кнопками вахтёра."""
    visit = get_object_or_404(
        GuestVisit.objects.select_related("host__user", "host__room", "approved_by"),
        id=visit_id,
        pass_token=token,
    )
    is_host = (
        getattr(request.user, "student_profile", None)
        and request.user.student_profile.id == visit.host_id
    )
    is_watchman_or_staff = (
        request.user.role
        in {"watchman", "commandant", "chairman", "elder", "secretary", "manager"}
        or request.user.is_superuser
    )

    if not (is_host or is_watchman_or_staff):
        return HttpResponseForbidden("Доступ к пропуску гостя ограничен.")

    if (
        request.method == "POST"
        and is_watchman_or_staff
        and visit.status == GuestVisit.Status.APPROVED
    ):
        action = request.POST.get("action")
        if action == "mark_arrived" and not visit.arrived_at:
            visit.arrived_at = timezone.now()
            visit.save(update_fields=["arrived_at"])
            messages.success(
                request, f"Приход гостя «{visit.guest_name}» зафиксирован."
            )
        elif action == "mark_left" and visit.arrived_at and not visit.left_at:
            visit.left_at = timezone.now()
            visit.save(update_fields=["left_at"])
            messages.info(request, f"Уход гостя «{visit.guest_name}» зафиксирован.")
        return redirect("guest_qr_pass", visit_id=visit.id, token=visit.pass_token)

    today = date.today()
    is_valid_today = (
        visit.status == GuestVisit.Status.APPROVED
        and visit.visit_date == today
        and not visit.left_at
    )
    pass_url = request.build_absolute_uri(
        reverse("guest_qr_pass", args=[visit.id, visit.pass_token])
    )

    return render(
        request,
        "accounts/guest_qr_pass.html",
        {
            "visit": visit,
            "is_valid_today": is_valid_today,
            "is_watchman_or_staff": is_watchman_or_staff,
            "pass_url": pass_url,
            "today": today,
        },
    )


@login_required
def pending_change_file_view(request, req_id):
    """Защищённая отдача файла из заявки на модерацию."""
    req_obj = get_object_or_404(
        ProfileChangeRequest.objects.select_related("student__user"), id=req_id
    )
    is_owner = req_obj.student.user_id == request.user.id
    is_mod = _can_view_students_db(request.user)
    if not (is_owner or is_mod):
        return HttpResponseForbidden("Доступ запрещён.")
    if not req_obj.new_file:
        raise Http404("Файл не найден.")
    content_type, _ = mimetypes.guess_type(req_obj.new_file.name)
    return FileResponse(
        req_obj.new_file.open("rb"),
        content_type=content_type or "application/octet-stream",
    )


@login_required
def profile_changes_moderation(request):
    """Модерация заявок студентов на смену фото 3×4 и важных документов."""
    if not _can_view_students_db(request.user):
        return HttpResponseForbidden(
            "Доступ только для коменданта, председателя и секретаря."
        )

    if request.method == "POST":
        action = request.POST.get("action")
        req_obj = get_object_or_404(
            ProfileChangeRequest.objects.select_related("student__user"),
            id=request.POST.get("req_id"),
            status=ProfileChangeRequest.Status.PENDING,
        )
        comment = request.POST.get("decision_comment", "").strip()

        if action == "approve":
            profile = req_obj.student
            setattr(profile, req_obj.field_name, req_obj.new_file)
            if req_obj.new_date:
                if req_obj.field_name == ProfileChangeRequest.FieldChoice.FLUOROGRAPHY:
                    profile.fluorography_date = req_obj.new_date
                elif req_obj.field_name == ProfileChangeRequest.FieldChoice.MED_086:
                    profile.med_086_date = req_obj.new_date
            if req_obj.field_name == ProfileChangeRequest.FieldChoice.DERMA:
                profile.has_dermatologist = True
            profile.save()

            req_obj.status = ProfileChangeRequest.Status.APPROVED
            req_obj.decision_comment = comment
            req_obj.reviewed_by = request.user
            req_obj.reviewed_at = timezone.now()
            req_obj.save()

            log_audit(
                request,
                AuditLog.Category.STUDENT,
                f"Одобрена смена: {req_obj.get_field_name_display()}",
                f"Студент: {profile.user.full_name}",
            )
            title = f"Обновление одобрено: {req_obj.get_field_name_display()}"
            msg = f"Ваш новый файл ({req_obj.get_field_name_display()}) проверен и добавлен в карточку."
            Notification.objects.create(
                recipient=profile.user, sender=request.user, title=title, message=msg
            )
            send_external_notification(profile.user, title, msg, category="info")
            messages.success(
                request,
                f"Одобрено: {profile.user.full_name} ({req_obj.get_field_name_display()}).",
            )

        elif action == "reject":
            req_obj.status = ProfileChangeRequest.Status.REJECTED
            req_obj.decision_comment = comment or "Файл не соответствует требованиям"
            req_obj.reviewed_by = request.user
            req_obj.reviewed_at = timezone.now()
            req_obj.save()

            title = f"Обновление отклонено: {req_obj.get_field_name_display()}"
            msg = f"Заявка на обновление «{req_obj.get_field_name_display()}» отклонена. Причина: {req_obj.decision_comment}"
            Notification.objects.create(
                recipient=req_obj.student.user,
                sender=request.user,
                category=Notification.Category.WARNING,
                title=title,
                message=msg,
            )
            send_external_notification(
                req_obj.student.user, title, msg, category="warning"
            )
            messages.info(
                request, f"Заявка отклонена: {req_obj.student.user.full_name}."
            )

        return redirect("profile_changes_moderation")

    pending = ProfileChangeRequest.objects.select_related(
        "student__user", "student__room"
    ).filter(status=ProfileChangeRequest.Status.PENDING)
    history = ProfileChangeRequest.objects.select_related(
        "student__user", "reviewed_by"
    ).exclude(status=ProfileChangeRequest.Status.PENDING)[:25]

    return render(
        request,
        "accounts/profile_changes.html",
        {"pending": pending, "history": history},
    )


@login_required
def watchman_dashboard(request):
    """Рабочее место вахтёра: проверка пропусков, гости на сегодня, АПС («Аврора») и график смен."""
    allowed_roles = {"watchman", "commandant", "chairman", "manager"}
    if request.user.role not in allowed_roles and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ только для вахты и администрации.")

    can_edit_watchman_data = (
        request.user.role in {"commandant", "chairman", "manager"}
        or request.user.is_superuser
    )
    today = date.today()

    if request.method == "POST":
        action = request.POST.get("action")

        if action in {"mark_arrived", "mark_left"}:
            visit = get_object_or_404(
                GuestVisit,
                id=request.POST.get("visit_id"),
                status=GuestVisit.Status.APPROVED,
            )
            if action == "mark_arrived" and not visit.arrived_at:
                visit.arrived_at = timezone.now()
                visit.save(update_fields=["arrived_at"])
                messages.success(request, f"Приход гостя «{visit.guest_name}» отмечен.")
            elif action == "mark_left" and visit.arrived_at and not visit.left_at:
                visit.left_at = timezone.now()
                visit.save(update_fields=["left_at"])
                messages.info(request, f"Уход гостя «{visit.guest_name}» отмечен.")
            return redirect("watchman_dashboard")

        elif action == "add_alarm_zone" and can_edit_watchman_data:
            code = request.POST.get("zone_code", "").strip()
            loc = request.POST.get("location", "").strip()
            if code and loc:
                FireAlarmZone.objects.update_or_create(
                    zone_code=code,
                    defaults={
                        "location": loc,
                        "floor": int(request.POST.get("floor") or 1),
                        "sensor_type": request.POST.get("sensor_type", "").strip()
                        or "Дымовой",
                        "notes": request.POST.get("notes", "").strip(),
                    },
                )
                messages.success(request, f"Датчик «{code}» сохранён.")
            return redirect("watchman_dashboard")

        elif action == "delete_alarm_zone" and can_edit_watchman_data:
            FireAlarmZone.objects.filter(id=request.POST.get("zone_id")).delete()
            messages.info(request, "Запись датчика удалена.")
            return redirect("watchman_dashboard")

        elif action == "add_shift" and can_edit_watchman_data:
            s_date = parse_date(request.POST.get("shift_date") or "")
            w_id = request.POST.get("watchman_id") or None
            w_user = User.objects.filter(id=w_id).first() if w_id else None
            w_name = request.POST.get("watchman_name", "").strip() or (
                w_user.full_name if w_user else ""
            )
            if s_date and w_name:
                WatchmanShift.objects.create(
                    date=s_date,
                    watchman=w_user,
                    watchman_name=w_name,
                    shift_type=request.POST.get(
                        "shift_type", WatchmanShift.ShiftType.FULL_DAY
                    ),
                    notes=request.POST.get("notes", "").strip(),
                )
                messages.success(
                    request, f"Смена на {s_date:%d.%m.%Y} ({w_name}) добавлена."
                )
            return redirect("watchman_dashboard")

        elif action == "delete_shift" and can_edit_watchman_data:
            WatchmanShift.objects.filter(id=request.POST.get("shift_id")).delete()
            messages.info(request, "Смена удалена из графика.")
            return redirect("watchman_dashboard")

    # Быстрый поиск студента по фамилии или комнате (для проверки пропуска без QR)
    q_pass = request.GET.get("q_pass", "").strip()
    found_students = []
    if q_pass:
        q_low = q_pass.lower()
        qs = StudentProfile.objects.select_related("user", "room").filter(
            approval_status=StudentProfile.ApprovalStatus.APPROVED
        )
        found_students = [
            s
            for s in qs
            if q_low
            in f"{s.user.full_name} {s.room.number if s.room else ''} {s.institute}".lower()
        ][:10]

    today_guests = (
        GuestVisit.objects.select_related("host__user", "host__room")
        .filter(visit_date=today, status=GuestVisit.Status.APPROVED)
        .order_by("left_at", "time_from", "guest_name")
    )
    alarm_zones = FireAlarmZone.objects.all()
    upcoming_shifts = WatchmanShift.objects.filter(date__gte=today).order_by(
        "date", "shift_type"
    )[:30]
    watchmen_users = User.objects.filter(
        role=User.Role.WATCHMAN, is_active=True
    ).order_by("last_name")

    return render(
        request,
        "accounts/watchman_dashboard.html",
        {
            "today": today,
            "q_pass": q_pass,
            "found_students": found_students,
            "today_guests": today_guests,
            "alarm_zones": alarm_zones,
            "upcoming_shifts": upcoming_shifts,
            "watchmen_users": watchmen_users,
            "shift_types": WatchmanShift.ShiftType.choices,
            "can_edit": can_edit_watchman_data,
        },
    )


@login_required
def manager_dashboard(request):
    """Рабочее место завхоза: заявки на ремонт, бельё и приёмка комнат при выселении."""
    if (
        request.user.role not in {"manager", "commandant"}
        and not request.user.is_superuser
    ):
        return HttpResponseForbidden("Доступ только для завхоза и коменданта.")

    from maintenance.models import LinenRecord, RepairRequest

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "update_repair_status":
            req_id = (request.POST.get("request_id") or "").strip()
            new_status = request.POST.get("status")
            if req_id.isdigit() and new_status in dict(RepairRequest.Status.choices):
                req = get_object_or_404(RepairRequest, id=int(req_id))
                req.status = new_status
                req.save(update_fields=["status", "updated_at"])
                messages.success(request, f"Статус заявки №{req.id} обновлён.")
            return redirect("manager_dashboard")

    active_repairs = (
        RepairRequest.objects.select_related("room", "author")
        .filter(status__in=[RepairRequest.Status.NEW, RepairRequest.Status.IN_PROGRESS])
        .order_by("status", "-created_at")[:15]
    )
    active_evictions = (
        StudentProfile.objects.select_related("user", "room")
        .filter(is_evicted=False, eviction_in_progress=True)
        .order_by("room__number")
    )

    stats = {
        "new_repairs": RepairRequest.objects.filter(
            status=RepairRequest.Status.NEW
        ).count(),
        "in_progress_repairs": RepairRequest.objects.filter(
            status=RepairRequest.Status.IN_PROGRESS
        ).count(),
        "active_linen": LinenRecord.objects.filter(is_returned=False).count(),
        "evictions": active_evictions.count(),
    }

    return render(
        request,
        "accounts/manager_dashboard.html",
        {
            "stats": stats,
            "active_repairs": active_repairs,
            "active_evictions": active_evictions,
            "repair_statuses": RepairRequest.Status.choices,
        },
    )
