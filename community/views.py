from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from accounts.models import Sector, StudentProfile, User
from .models import BudgetItem, DirectMessage, Event, EventAttendance, InfoArticle, NewsPost, Notification, CouncilMember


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
    articles = InfoArticle.objects.filter(is_faq=False, is_guide=False)
    guide_articles = InfoArticle.objects.filter(is_guide=True)
    faqs = InfoArticle.objects.filter(is_faq=True)
    council_members = CouncilMember.objects.all()
    return render(
        request,
        "community/info.html",
        {
            "articles": articles,
            "guide_articles": guide_articles,
            "faqs": faqs,
            "council_members": council_members,
        },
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

def _can_broadcast(user):
    return user.role != "student" or user.is_superuser


@login_required
def messages_hub(request):
    can_broadcast = _can_broadcast(request.user)

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "mark_all_read":
            Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
            return redirect("messages_hub")

        if action == "mark_read":
            notif_id = request.POST.get("notif_id")
            Notification.objects.filter(id=notif_id, recipient=request.user).update(is_read=True)
            return redirect("messages_hub")

        if action == "broadcast" and can_broadcast:
            target = request.POST.get("target")
            category = request.POST.get("category", Notification.Category.INFO)
            title = request.POST.get("title", "").strip()
            text = request.POST.get("message", "").strip()

            if title and text:
                recipients = User.objects.none()
                if target == "all":
                    recipients = User.objects.filter(is_active=True).exclude(id=request.user.id)
                elif target == "sector":
                    sector_id = request.POST.get("sector_id")
                    if sector_id:
                        recipients = User.objects.filter(
                            student_profile__room__sector_id=sector_id,
                            student_profile__is_evicted=False,
                        ).distinct()
                elif target == "user":
                    user_id = request.POST.get("user_id")
                    if user_id:
                        recipients = User.objects.filter(id=user_id)

                notifs = [
                    Notification(
                        recipient=u,
                        sender=request.user,
                        category=category,
                        title=title,
                        message=text,
                    )
                    for u in recipients
                ]
                Notification.objects.bulk_create(notifs)
                messages.success(request, f"Рассылка отправлена ({len(notifs)} чел.).")
            return redirect("messages_hub")

    notifications = Notification.objects.select_related("sender").filter(recipient=request.user)[:50]
    sectors = Sector.objects.all()
    all_users = User.objects.filter(is_active=True).exclude(id=request.user.id).order_by("last_name", "first_name")

    return render(
        request,
        "community/messages_hub.html",
        {
            "notifications": notifications,
            "can_broadcast": can_broadcast,
            "categories": Notification.Category.choices,
            "sectors": sectors,
            "all_users": all_users,
        },
    )


@login_required
def direct_messages(request, user_id=None):
    # Собираем список всех, с кем уже есть переписка
    all_my_msgs = DirectMessage.objects.filter(
        Q(sender=request.user) | Q(recipient=request.user)
    ).select_related("sender", "recipient").order_by("-created_at")

    dialogs_map = {}
    for msg in all_my_msgs:
        partner = msg.recipient if msg.sender_id == request.user.id else msg.sender
        if partner.id not in dialogs_map:
            dialogs_map[partner.id] = {
                "user": partner,
                "last_message": msg,
                "unread": 0,
            }
        if msg.recipient_id == request.user.id and not msg.is_read:
            dialogs_map[partner.id]["unread"] += 1

    active_partner = None
    chat_messages = []

    if user_id:
        active_partner = get_object_or_404(User, id=user_id)
        if active_partner.id == request.user.id:
            return redirect("direct_messages")

        if request.method == "POST":
            text = request.POST.get("text", "").strip()
            if text:
                DirectMessage.objects.create(
                    sender=request.user,
                    recipient=active_partner,
                    text=text,
                )
            return redirect("direct_messages_chat", user_id=active_partner.id)

        # Отмечаем входящие от этого собеседника прочитанными
        DirectMessage.objects.filter(
            sender=active_partner, recipient=request.user, is_read=False
        ).update(is_read=True)
        if active_partner.id in dialogs_map:
            dialogs_map[active_partner.id]["unread"] = 0

        chat_messages = DirectMessage.objects.filter(
            Q(sender=request.user, recipient=active_partner)
            | Q(sender=active_partner, recipient=request.user)
        ).select_related("sender")

    all_users = User.objects.filter(is_active=True).exclude(id=request.user.id).order_by("last_name", "first_name")

    return render(
        request,
        "community/direct_messages.html",
        {
            "dialogs": list(dialogs_map.values()),
            "active_partner": active_partner,
            "chat_messages": chat_messages,
            "all_users": all_users,
        },
    )

def guest_home(request):
    """Гостевая страница: Гид первокурсника, картинки, контакты и ссылки на сообщества."""
    guide_articles = InfoArticle.objects.filter(is_guide=True)
    # Список имён файлов-карточек из папки static/img/guide/
    guide_images = [
        ("guide/1.jpg", "Как устроено общежитие"),
        ("guide/2.jpg", "Что где находится"),
        ("guide/3.jpg", "Какие у нас комнаты"),
        ("guide/4.jpg", "Что выдают и что привезти"),
        ("guide/5.jpg", "Остались вопросы?"),
    ]
    return render(
        request,
        "community/guest_home.html",
        {
            "guide_articles": guide_articles,
            "guide_images": guide_images,
        },
    )