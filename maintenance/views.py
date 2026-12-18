from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render

from accounts.models import Room, StudentProfile

from .models import LinenRecord, RepairRequest


def _can_manage_repairs(user):
    return user.role in {"commandant", "manager"} or user.is_superuser


@login_required
def repair_list(request):
    can_manage = _can_manage_repairs(request.user)
    profile = getattr(request.user, "student_profile", None)

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "create":
            category = request.POST.get("category", RepairRequest.Category.OTHER)
            description = request.POST.get("description", "").strip()
            room_id = request.POST.get("room")
            room = (
                Room.objects.filter(id=room_id).first()
                if room_id
                else (profile.room if profile else None)
            )

            if description:
                RepairRequest.objects.create(
                    author=request.user,
                    room=room,
                    category=category,
                    description=description,
                )
            return redirect("repair_list")

        if action == "update_status" and can_manage:
            req_id = request.POST.get("request_id")
            new_status = request.POST.get("status")
            repair_req = get_object_or_404(RepairRequest, id=req_id)
            if new_status in dict(RepairRequest.Status.choices):
                repair_req.status = new_status
                repair_req.save()
            return redirect(request.get_full_path())

    if can_manage:
        requests_qs = RepairRequest.objects.select_related("author", "room").all()
    else:
        requests_qs = RepairRequest.objects.select_related("room").filter(
            author=request.user
        )

    status_filter = request.GET.get("status", "all")
    valid_statuses = {code for code, _ in RepairRequest.Status.choices}
    if status_filter not in valid_statuses:
        status_filter = "all"

    sort_by = request.GET.get("sort", "newest")
    if sort_by not in {"newest", "oldest"}:
        sort_by = "newest"

    status_counts = {"all": requests_qs.count()}
    for code, _label in RepairRequest.Status.choices:
        status_counts[code] = requests_qs.filter(status=code).count()

    status_tabs = [
        {"code": "all", "label": "Все", "count": status_counts["all"]},
        {"code": "new", "label": "Новые", "count": status_counts["new"]},
        {
            "code": "in_progress",
            "label": "В работе",
            "count": status_counts["in_progress"],
        },
        {"code": "done", "label": "Выполнены", "count": status_counts["done"]},
        {
            "code": "rejected",
            "label": "Отклонённые",
            "count": status_counts["rejected"],
        },
    ]

    if status_filter != "all":
        requests_qs = requests_qs.filter(status=status_filter)
    if sort_by == "oldest":
        requests_qs = requests_qs.order_by("created_at", "id")
    else:
        requests_qs = requests_qs.order_by("-created_at", "-id")

    return render(
        request,
        "maintenance/repair_list.html",
        {
            "requests": requests_qs,
            "categories": RepairRequest.Category.choices,
            "statuses": RepairRequest.Status.choices,
            "rooms": Room.objects.all(),
            "user_room": profile.room if profile else None,
            "can_manage": can_manage,
            "status_filter": status_filter,
            "sort_by": sort_by,
            "status_tabs": status_tabs,
        },
    )


@login_required
def linen_list(request):
    if not _can_manage_repairs(request.user):
        return HttpResponseForbidden("Доступ только для завхоза и коменданта.")

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "issue":
            student_id = request.POST.get("student_id")
            sets_count = int(request.POST.get("sets_count") or 1)
            student = StudentProfile.objects.filter(id=student_id).first()
            if student:
                LinenRecord.objects.create(
                    student=student,
                    sets_count=sets_count,
                    issued_by=request.user,
                )
                messages.success(
                    request, f"Выдача белья записана: {student.user.full_name}."
                )
        elif action == "toggle_return":
            record = get_object_or_404(LinenRecord, id=request.POST.get("record_id"))
            record.is_returned = not record.is_returned
            record.returned_date = date.today() if record.is_returned else None
            record.save()
        elif action == "delete":
            LinenRecord.objects.filter(id=request.POST.get("record_id")).delete()
            messages.info(request, "Запись удалена из журнала белья.")
        return redirect("linen_list")

    q = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "all")

    records_qs = LinenRecord.objects.select_related(
        "student__user", "student__room"
    ).all()
    if status_filter == "active":
        records_qs = records_qs.filter(is_returned=False)
    elif status_filter == "returned":
        records_qs = records_qs.filter(is_returned=True)

    if q:
        q_lower = q.lower()
        records = [
            r
            for r in records_qs
            if q_lower
            in f"{r.student.user.full_name} {r.student.room.number if r.student.room else ''} {r.student.group_number}".lower()
        ]
    else:
        records = list(records_qs)

    students = (
        StudentProfile.objects.select_related("user", "room")
        .filter(
            is_evicted=False, approval_status=StudentProfile.ApprovalStatus.APPROVED
        )
        .order_by("room__number", "user__last_name")
    )

    paginator = Paginator(records, 30)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "maintenance/linen_list.html",
        {
            "records": page_obj.object_list,
            "page_obj": page_obj,
            "students": students,
            "q": q,
            "status_filter": status_filter,
        },
    )


@login_required
def laundry_view(request):
    return render(request, "maintenance/laundry.html")
