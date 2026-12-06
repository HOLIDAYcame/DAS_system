from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q, Sum
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from accounts.models import Sector, StudentProfile, User
from datetime import date
from decimal import Decimal, InvalidOperation
from .models import (
    Budget,
    BudgetItem,
    CouncilMember,
    DirectMessage,
    Event,
    EventAttendance,
    InfoArticle,
    NewsPost,
    Notification,
)



def _can_create_event(user):
    return user.role in {"cultural", "sport", "sanitary", "chairman", "commandant"} or user.is_superuser


def _can_create_post(user):
    return user.role in {"media", "chairman", "commandant"} or user.is_superuser


def _can_mark_attendance(user):
    return user.role != "student" or user.is_superuser


@login_required
def community_home(request):
    """Редирект со старого маршрута на Мероприятия, чтобы ничего не сломалось."""
    return redirect("events_list")


@login_required
def media_list(request):
    """Отдельный раздел «Медиа» с постами и картинками."""
    can_post = _can_create_post(request.user)

    if request.method == "POST" and can_post:
        action = request.POST.get("action")
        if action == "create_post":
            title = request.POST.get("title", "").strip()
            content = request.POST.get("content", "").strip()
            is_pinned = request.POST.get("is_pinned") == "on"
            image = request.FILES.get("image")
            if title and content:
                NewsPost.objects.create(
                    title=title,
                    content=content,
                    image=image,
                    is_pinned=is_pinned,
                    author=request.user,
                )
                messages.success(request, "Пост опубликован.")
        elif action == "delete_post":
            post_id = request.POST.get("post_id")
            NewsPost.objects.filter(id=post_id).delete()
            messages.info(request, "Пост удалён.")
        elif action == "toggle_pin":
            post = get_object_or_404(NewsPost, id=request.POST.get("post_id"))
            post.is_pinned = not post.is_pinned
            post.save()
            messages.info(request, "Пост закреплён." if post.is_pinned else "Пост откреплён.")
        return redirect("media_list")

    posts = NewsPost.objects.select_related("author").all()
    return render(
        request,
        "community/media.html",
        {"posts": posts, "can_post": can_post},
    )


@login_required
def events_list(request):
    """Отдельный раздел «Мероприятия» с фильтрацией по категориям и сортировкой."""
    can_event = _can_create_event(request.user)
    can_mark = _can_mark_attendance(request.user)

    if request.method == "POST" and can_event:
        action = request.POST.get("action")
        if action == "create_event":
            title = request.POST.get("title", "").strip()
            event_date = request.POST.get("date")
            category = request.POST.get("category", Event.Category.CULTURAL)
            location = request.POST.get("location", "").strip()
            points = int(request.POST.get("points") or 5)
            description = request.POST.get("description", "").strip()
            if title and event_date:
                Event.objects.create(
                    title=title,
                    date=event_date,
                    category=category,
                    location=location,
                    points=points,
                    description=description,
                    created_by=request.user,
                )
                messages.success(request, "Мероприятие создано.")
        elif action == "delete_event":
            Event.objects.filter(id=request.POST.get("event_id")).delete()
            messages.info(request, "Мероприятие удалено.")
        return redirect("events_list")

    selected_category = request.GET.get("category", "")
    sort_by = request.GET.get("sort", "upcoming")

    events_qs = Event.objects.select_related("created_by").all()
    if selected_category:
        events_qs = events_qs.filter(category=selected_category)

    if sort_by == "upcoming":
        today = date.today()
        upcoming = list(events_qs.filter(date__gte=today).order_by("date"))
        past = list(events_qs.filter(date__lt=today).order_by("-date"))
        events = upcoming + past
    elif sort_by == "oldest":
        events = events_qs.order_by("date")
    else:
        events = events_qs.order_by("-date")

    return render(
        request,
        "community/events.html",
        {
            "events": events,
            "categories": Event.Category.choices,
            "selected_category": selected_category,
            "sort_by": sort_by,
            "can_event": can_event,
            "can_mark": can_mark,
            "today": date.today(),
        },
    )


@login_required
def event_attendance(request, event_id):
    """Явочный лист с поиском, фильтрацией (был/не был) и ручной правкой баллов."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    event = get_object_or_404(Event, id=event_id)

    if request.method == "POST":
        # Обрабатываем только видимые в таблице строки, чтобы фильтр не стирал чужие отметки
        visible_ids = [int(x) for x in request.POST.getlist("visible_students") if x.isdigit()]
        checked_ids = set(int(x) for x in request.POST.getlist("students") if x.isdigit())

        existing_map = {
            a.student_id: a
            for a in EventAttendance.objects.filter(event=event, student_id__in=visible_ids)
        }

        for sid in visible_ids:
            if sid in checked_ids:
                raw_pts = request.POST.get(f"points_{sid}", "").strip()
                try:
                    pts = int(raw_pts) if raw_pts else event.points
                except ValueError:
                    pts = event.points

                if sid in existing_map:
                    att = existing_map[sid]
                    if att.points_awarded != pts:
                        att.points_awarded = pts
                        att.marked_by = request.user
                        att.save()
                else:
                    EventAttendance.objects.create(
                        event=event,
                        student_id=sid,
                        points_awarded=pts,
                        marked_by=request.user,
                    )
            else:
                if sid in existing_map:
                    existing_map[sid].delete()

        messages.success(request, "Явочный лист и баллы сохранены.")
        # Сохраняем текущие параметры поиска/фильтра после редиректа
        query_str = request.POST.get("return_query", "")
        return redirect(f"{request.path}?{query_str}" if query_str else request.path)

    # Параметры поиска, фильтрации и сортировки
    q = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "all")
    sort_by = request.GET.get("sort", "room")

    students_qs = StudentProfile.objects.select_related("user", "room").filter(
        is_evicted=False,
        approval_status=StudentProfile.ApprovalStatus.APPROVED,
    )
    att_map = {
        a.student_id: a.points_awarded
        for a in EventAttendance.objects.filter(event=event)
    }

    rows = []
    q_lower = q.lower()
    for s in students_qs:
        is_present = s.id in att_map
        pts = att_map.get(s.id, event.points)

        # Регистронезависимый поиск на кириллице (работает в SQLite)
        if q_lower:
            haystack = f"{s.user.full_name} {s.room.number if s.room else ''} {s.group_number}".lower()
            if q_lower not in haystack:
                continue

        if status_filter == "present" and not is_present:
            continue
        if status_filter == "absent" and is_present:
            continue

        rows.append({
            "student": s,
            "is_present": is_present,
            "points": pts,
        })

    if sort_by == "name":
        rows.sort(key=lambda r: r["student"].user.full_name.lower())
    elif sort_by == "present_first":
        rows.sort(key=lambda r: (not r["is_present"], r["student"].user.full_name.lower()))
    elif sort_by == "points":
        rows.sort(key=lambda r: (-r["points"] if r["is_present"] else 1, r["student"].user.full_name.lower()))
    else:
        rows.sort(key=lambda r: (r["student"].room.number if r["student"].room else "9999", r["student"].user.full_name.lower()))

    return render(
        request,
        "community/attendance.html",
        {
            "event": event,
            "rows": rows,
            "total_present": len(att_map),
            "q": q,
            "status_filter": status_filter,
            "sort_by": sort_by,
            "return_query": request.GET.urlencode(),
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

def _can_manage_budget(user):
    return user.role in {"proforg", "chairman", "commandant"} or user.is_superuser


@login_required
def budget_list(request):
    """Список всех смет и создание новой сметы."""
    if not _can_manage_budget(request.user):
        return HttpResponseForbidden("Доступ только для профорга, председателя и коменданта.")

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_budget":
            title = request.POST.get("title", "").strip()
            event_id = request.POST.get("event_id") or None
            notes = request.POST.get("notes", "").strip()
            if title:
                event = Event.objects.filter(id=event_id).first() if event_id else None
                new_budget = Budget.objects.create(
                    title=title,
                    event=event,
                    notes=notes,
                    created_by=request.user,
                )
                messages.success(request, f"Смета «{title}» создана.")
                return redirect("budget_detail", budget_id=new_budget.id)
        elif action == "delete_budget":
            Budget.objects.filter(id=request.POST.get("budget_id")).delete()
            messages.info(request, "Смета удалена.")
        return redirect("budget_list")

    budgets = (
        Budget.objects.select_related("created_by", "event")
        .annotate(
            items_count=Count("items"),
            total_sum=Sum("items__estimated_cost"),
        )
        .order_by("-created_at")
    )
    events = Event.objects.all().order_by("-date")[:30]
    grand_total = sum((b.total_sum or 0 for b in budgets), 0)

    return render(
        request,
        "community/budget.html",
        {
            "budgets": budgets,
            "events": events,
            "grand_total": grand_total,
        },
    )


@login_required
def budget_detail(request, budget_id):
    """Позиции конкретной сметы + Ч/Б печать бланка."""
    if not _can_manage_budget(request.user):
        return HttpResponseForbidden("Доступ только для профорга, председателя и коменданта.")

    budget = get_object_or_404(Budget.objects.select_related("created_by", "event"), id=budget_id)

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "add_item":
            title = request.POST.get("title", "").strip()
            unit = request.POST.get("unit", "шт.").strip() or "шт."
            try:
                quantity = max(1, int(request.POST.get("quantity") or 1))
            except ValueError:
                quantity = 1
            try:
                unit_price = Decimal(str(request.POST.get("unit_price") or "0").replace(",", "."))
            except InvalidOperation:
                unit_price = Decimal("0")

            if title:
                BudgetItem.objects.create(
                    budget=budget,
                    title=title,
                    quantity=quantity,
                    unit=unit,
                    unit_price=unit_price,
                    estimated_cost=unit_price * quantity,
                    created_by=request.user,
                )
                messages.success(request, "Позиция добавлена в смету.")

        elif action == "update_item_status":
            item = get_object_or_404(BudgetItem, id=request.POST.get("item_id"), budget=budget)
            new_status = request.POST.get("status")
            if new_status in dict(BudgetItem.Status.choices):
                item.status = new_status
                item.save()

        elif action == "delete_item":
            BudgetItem.objects.filter(id=request.POST.get("item_id"), budget=budget).delete()
            messages.info(request, "Позиция удалена.")

        elif action == "update_budget":
            new_title = request.POST.get("title", "").strip()
            new_status = request.POST.get("status")
            new_notes = request.POST.get("notes", "").strip()
            if new_title:
                budget.title = new_title
            if new_status in dict(Budget.Status.choices):
                budget.status = new_status
            budget.notes = new_notes
            budget.save()
            messages.success(request, "Параметры сметы обновлены.")

        return redirect("budget_detail", budget_id=budget.id)

    items = budget.items.select_related("created_by").all()
    total_sum = items.aggregate(total=Sum("estimated_cost"))["total"] or 0

    return render(
        request,
        "community/budget_detail.html",
        {
            "budget": budget,
            "items": items,
            "total_sum": total_sum,
            "budget_statuses": Budget.Status.choices,
            "item_statuses": BudgetItem.Status.choices,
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
    ).select_related(
        "sender", "recipient", "sender__student_profile__room", "recipient__student_profile__room"
    ).order_by("-created_at")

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

    all_users = (
        User.objects.filter(is_active=True)
        .exclude(id=request.user.id)
        .select_related("student_profile__room")
        .order_by("last_name", "first_name")
    )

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