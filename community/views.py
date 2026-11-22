from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from accounts.models import StudentProfile
from .models import Event, EventAttendance, InfoArticle, NewsPost
from django.db.models import Sum
from .models import BudgetItem, Event, EventAttendance, InfoArticle, NewsPost


def _can_create_event(user):
    return user.role in {"cultural", "sport", "sanitary", "chairman", "commandant"} or user.is_superuser


def _can_create_post(user):
    return user.role in {"media", "chairman", "commandant"} or user.is_superuser


def _can_mark_attendance(user):
    return user.role != "student" or user.is_superuser


@login_required
def community_home(request):
    can_event = _can_create_event(request.user)
    can_post = _can_create_post(request.user)

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "create_event" and can_event:
            title = request.POST.get("title", "").strip()
            event_date = request.POST.get("date")
            category = request.POST.get("category", Event.Category.CULTURAL)
            points = int(request.POST.get("points") or 5)
            description = request.POST.get("description", "").strip()
            if title and event_date:
                Event.objects.create(
                    title=title,
                    date=event_date,
                    category=category,
                    points=points,
                    description=description,
                    created_by=request.user,
                )
            return redirect("community_home")

        if action == "create_post" and can_post:
            title = request.POST.get("title", "").strip()
            content = request.POST.get("content", "").strip()
            if title and content:
                NewsPost.objects.create(
                    title=title,
                    content=content,
                    author=request.user,
                )
            return redirect("community_home")

    return render(
        request,
        "community/home.html",
        {
            "events": Event.objects.all(),
            "posts": NewsPost.objects.select_related("author").all(),
            "categories": Event.Category.choices,
            "can_event": can_event,
            "can_post": can_post,
            "can_mark": _can_mark_attendance(request.user),
        },
    )


@login_required
def event_attendance(request, event_id):
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации")

    event = get_object_or_404(Event, id=event_id)
    students = StudentProfile.objects.select_related("user", "room").filter(is_evicted=False).order_by("room__number", "user__last_name")

    if request.method == "POST":
        selected_ids = set(map(int, request.POST.getlist("students")))
        existing_ids = set(
            EventAttendance.objects.filter(event=event).values_list("student_id", flat=True)
        )

        # Удаляем снятые галочки
        to_remove = existing_ids - selected_ids
        if to_remove:
            EventAttendance.objects.filter(event=event, student_id__in=to_remove).delete()

        # Добавляем новые отметки
        to_add = selected_ids - existing_ids
        EventAttendance.objects.bulk_create([
            EventAttendance(
                event=event,
                student_id=sid,
                points_awarded=event.points,
                marked_by=request.user,
            )
            for sid in to_add
        ])
        return redirect("event_attendance", event_id=event.id)

    attended_ids = set(
        EventAttendance.objects.filter(event=event).values_list("student_id", flat=True)
    )

    return render(
        request,
        "community/attendance.html",
        {
            "event": event,
            "students": students,
            "attended_ids": attended_ids,
        },
    )


@login_required
def info_page(request):
    articles = InfoArticle.objects.filter(is_faq=False)
    faqs = InfoArticle.objects.filter(is_faq=True)
    return render(
        request,
        "community/info.html",
        {"articles": articles, "faqs": faqs},
    )

@login_required
def budget_list(request):
    if request.user.role not in {"proforg", "chairman", "commandant"} and not request.user.is_superuser:
        return HttpResponseForbidden("Доступ только для профорга, председателя и коменданта.")

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create":
            title = request.POST.get("title", "").strip()
            quantity = int(request.POST.get("quantity") or 1)
            cost = request.POST.get("estimated_cost") or 0
            if title:
                BudgetItem.objects.create(
                    title=title,
                    quantity=quantity,
                    estimated_cost=cost,
                    created_by=request.user,
                )
        elif action == "update_status":
            item = get_object_or_404(BudgetItem, id=request.POST.get("item_id"))
            new_status = request.POST.get("status")
            if new_status in dict(BudgetItem.Status.choices):
                item.status = new_status
                item.save()
        return redirect("budget_list")

    items = BudgetItem.objects.select_related("created_by").all()
    total_sum = items.aggregate(total=Sum("estimated_cost"))["total"] or 0

    return render(
        request,
        "community/budget.html",
        {
            "items": items,
            "statuses": BudgetItem.Status.choices,
            "total_sum": total_sum,
        },
    )