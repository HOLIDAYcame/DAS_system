import random
import secrets
from io import BytesIO
from collections import defaultdict
from django.utils import timezone
from django.urls import reverse
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q, Sum
from django.http import HttpResponseForbidden, JsonResponse, HttpResponse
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
    EventRaffleWinner,
    MerchReward,
    WorkPlan,
    WorkPlanItem,
)

MERCH_PRESETS = [
    "Кружка",
    "Блокнот",
    "Ручка",
    "Шоппер",
    "Стикерпак",
    "Значок",
    "Бутылка для воды",
    "Футболка",
]


def _check_merch_milestone(student, actor=None):
    """Если студент достиг 5, 10, 15... мероприятий — создаёт право на раздатку и шлёт уведомление."""
    total_attended = EventAttendance.objects.filter(student=student).count()
    for milestone in range(5, total_attended + 1, 5):
        _, created = MerchReward.objects.get_or_create(
            student=student,
            milestone=milestone,
        )
        if created:
            Notification.objects.create(
                recipient=student.user,
                sender=actor,
                category=Notification.Category.EVENT,
                title=f"Вы заработали раздатку! ({milestone} мероприятий)",
                message=(
                    f"Поздравляем! Вы посетили уже {milestone} мероприятий общежития. "
                    "Подойдите к профоргу или культоргу студсовета, чтобы забрать фирменную раздатку."
                ),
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
                    att = EventAttendance.objects.create(
                        event=event,
                        student_id=sid,
                        points_awarded=pts,
                        marked_by=request.user,
                    )
                    _check_merch_milestone(att.student, actor=request.user)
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
        a.student_id: (a.points_awarded, a.via_qr)
        for a in EventAttendance.objects.filter(event=event)
    }

    rows = []
    q_lower = q.lower()
    for s in students_qs:
        is_present = s.id in att_map
        pts, via_qr = att_map.get(s.id, (event.points, False))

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
            "via_qr": via_qr,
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

def _ensure_event_qr_credentials(event):
    changed = False
    if not event.checkin_token:
        event.checkin_token = secrets.token_hex(8)
        changed = True
    if not event.checkin_pin:
        event.checkin_pin = f"{random.randint(1000, 9999)}"
        changed = True
    if changed:
        event.save(update_fields=["checkin_token", "checkin_pin"])


@login_required
def event_qr_panel(request, event_id):
    """Экран организатора для QR-отметки на мероприятии."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    event = get_object_or_404(Event, id=event_id)
    _ensure_event_qr_credentials(event)

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "toggle_open":
            event.qr_checkin_open = not event.qr_checkin_open
            event.save(update_fields=["qr_checkin_open"])
            messages.info(
                request,
                "QR-регистрация открыта." if event.qr_checkin_open else "QR-регистрация закрыта.",
            )
        elif action == "new_pin":
            event.checkin_pin = f"{random.randint(1000, 9999)}"
            event.save(update_fields=["checkin_pin"])
            messages.success(request, f"Новый PIN-код: {event.checkin_pin}")
        elif action == "new_token":
            event.checkin_token = secrets.token_hex(8)
            event.checkin_pin = f"{random.randint(1000, 9999)}"
            event.save(update_fields=["checkin_token", "checkin_pin"])
            messages.success(request, "QR-ссылка и PIN-код полностью обновлены.")
        return redirect("event_qr_panel", event_id=event.id)

    checkin_path = reverse("event_qr_checkin", args=[event.id, event.checkin_token])
    checkin_url = request.build_absolute_uri(checkin_path)
    attendances = (
        EventAttendance.objects.filter(event=event)
        .select_related("student__user", "student__room")
        .order_by("-marked_at")
    )

    return render(
        request,
        "community/event_qr_panel.html",
        {
            "event": event,
            "checkin_url": checkin_url,
            "attendances": attendances,
            "total_count": attendances.count(),
            "qr_count": attendances.filter(via_qr=True).count(),
        },
    )


@login_required
def event_qr_stats(request, event_id):
    """Лёгкий JSON для автообновления счётчика на экране организатора."""
    if not _can_mark_attendance(request.user):
        return JsonResponse({"error": "forbidden"}, status=403)

    event = get_object_or_404(Event, id=event_id)
    attendances = (
        EventAttendance.objects.filter(event=event)
        .select_related("student__user", "student__room")
        .order_by("-marked_at")
    )
    recent = [
        {
            "name": a.student.user.full_name,
            "room": a.student.room.number if a.student.room else "—",
            "via_qr": a.via_qr,
            "time": a.marked_at.strftime("%H:%M:%S"),
        }
        for a in attendances[:15]
    ]
    return JsonResponse({
        "total_count": attendances.count(),
        "qr_count": attendances.filter(via_qr=True).count(),
        "recent": recent,
    })


@login_required
def event_qr_checkin(request, event_id, token):
    """Страница отметки студента после сканирования QR-кода."""
    event = get_object_or_404(Event, id=event_id)
    profile = getattr(request.user, "student_profile", None)

    error = None
    already_marked = False
    just_marked = False

    if not event.checkin_token or event.checkin_token != token:
        error = "QR-код устарел или недействителен. Отсканируйте актуальный код у организатора."
    elif not profile or profile.is_evicted or profile.approval_status != StudentProfile.ApprovalStatus.APPROVED:
        error = "Отметка доступна только одобренным проживающим студентам."
    else:
        already_marked = EventAttendance.objects.filter(event=event, student=profile).exists()
        if not already_marked:
            if not event.qr_checkin_open:
                error = "Регистрация на это мероприятие сейчас закрыта организатором."
            elif request.method == "POST":
                entered_pin = request.POST.get("pin", "").strip()
                if entered_pin != event.checkin_pin:
                    error = "Неверный PIN-код. Уточните актуальный код у организатора."
                else:
                    EventAttendance.objects.get_or_create(
                        event=event,
                        student=profile,
                        defaults={
                            "points_awarded": event.points,
                            "marked_by": request.user,
                            "via_qr": True,
                        },
                    )
                    _check_merch_milestone(profile, actor=event.created_by)
                    just_marked = True
                    already_marked = True

    return render(
        request,
        "community/event_qr_checkin.html",
        {
            "event": event,
            "error": error,
            "already_marked": already_marked,
            "just_marked": just_marked,
        },
    )


@login_required
def event_raffle(request, event_id):
    """Розыгрыш, ручное добавление победителей и учёт выданной раздатки для Профкома."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    event = get_object_or_404(Event, id=event_id)

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "draw":
            prize = request.POST.get("prize", "").strip() or "Раздатка от студсовета"
            try:
                quantity = max(1, int(request.POST.get("quantity") or 1))
            except ValueError:
                quantity = 1

            won_ids = set(
                EventRaffleWinner.objects.filter(event=event).values_list("student_id", flat=True)
            )
            eligible = list(
                EventAttendance.objects.filter(event=event)
                .exclude(student_id__in=won_ids)
                .select_related("student__user", "student__room")
            )
            if not eligible:
                return JsonResponse({"error": "Нет доступных участников для розыгрыша."}, status=400)

            chosen = random.choice(eligible)
            win = EventRaffleWinner.objects.create(
                event=event,
                student=chosen.student,
                award_type=EventRaffleWinner.AwardType.RAFFLE,
                prize=prize,
                quantity=quantity,
                drawn_by=request.user,
            )
            return JsonResponse({
                "id": win.id,
                "name": chosen.student.user.full_name,
                "room": chosen.student.room.number if chosen.student.room else "—",
                "group": chosen.student.group_number or "—",
                "prize": win.prize,
                "quantity": win.quantity,
                "award_label": win.get_award_type_display(),
                "remaining": len(eligible) - 1,
            })

        elif action == "add_manual":
            student_id = request.POST.get("student_id")
            award_type = request.POST.get("award_type", EventRaffleWinner.AwardType.PLACE)
            prize_preset = request.POST.get("prize_preset", "").strip()
            prize_custom = request.POST.get("prize_custom", "").strip()
            prize = prize_custom or prize_preset or "Раздатка от студсовета"
            try:
                quantity = max(1, int(request.POST.get("quantity") or 1))
            except ValueError:
                quantity = 1

            student = StudentProfile.objects.filter(id=student_id).first()
            if student and award_type in dict(EventRaffleWinner.AwardType.choices):
                EventRaffleWinner.objects.create(
                    event=event,
                    student=student,
                    award_type=award_type,
                    prize=prize,
                    quantity=quantity,
                    drawn_by=request.user,
                )
                messages.success(request, f"Награда оформлена: {student.user.full_name} — {prize} ({quantity} шт.).")
            return redirect("event_raffle", event_id=event.id)

        elif action == "export_to_budget":
            winners_qs = EventRaffleWinner.objects.filter(event=event)
            if not winners_qs.exists():
                messages.warning(request, "Нет записей о выданной раздатке для переноса в смету.")
                return redirect("event_raffle", event_id=event.id)

            summary = defaultdict(int)
            for w in winners_qs:
                summary[w.prize.strip()] += w.quantity

            budget = Budget.objects.create(
                title=f"Отчёт по раздатке: {event.title}",
                event=event,
                status=Budget.Status.COMPLETED,
                notes=f"Сформировано автоматически по итогам мероприятия от {event.date.strftime('%d.%m.%Y')} (всего вручений: {winners_qs.count()}).",
                created_by=request.user,
            )
            for prize_name, qty in summary.items():
                BudgetItem.objects.create(
                    budget=budget,
                    title=prize_name,
                    quantity=qty,
                    unit="шт.",
                    unit_price=0,
                    estimated_cost=0,
                    status=BudgetItem.Status.PURCHASED,
                    created_by=request.user,
                )
            messages.success(request, "Ведомость перенесена в «Сметы» — осталось при желании указать цены за единицу.")
            return redirect("budget_detail", budget_id=budget.id)

        elif action == "delete_winner":
            EventRaffleWinner.objects.filter(id=request.POST.get("winner_id"), event=event).delete()
            messages.info(request, "Запись удалена.")
            return redirect("event_raffle", event_id=event.id)

        elif action == "reset_raffle":
            EventRaffleWinner.objects.filter(event=event).delete()
            messages.info(request, "Список победителей очищен.")
            return redirect("event_raffle", event_id=event.id)

    winners = EventRaffleWinner.objects.filter(event=event).select_related("student__user", "student__room")
    attendees = (
        EventAttendance.objects.filter(event=event)
        .select_related("student__user", "student__room")
        .order_by("student__user__last_name")
    )
    won_ids = set(winners.values_list("student_id", flat=True))
    eligible_names = [
        f"{a.student.user.full_name} (комн. {a.student.room.number if a.student.room else '—'})"
        for a in attendees
        if a.student_id not in won_ids
    ]

    # Сводка по предметам для Профкома
    merch_map = defaultdict(int)
    for w in winners:
        merch_map[w.prize.strip()] += w.quantity
    merch_summary = sorted(merch_map.items(), key=lambda x: (-x[1], x[0]))

    return render(
        request,
        "community/event_raffle.html",
        {
            "event": event,
            "winners": winners,
            "attendees": attendees,
            "eligible_count": len(eligible_names),
            "eligible_names": eligible_names,
            "total_attendees": attendees.count(),
            "award_types": EventRaffleWinner.AwardType.choices,
            "merch_presets": MERCH_PRESETS,
            "merch_summary": merch_summary,
        },
    )


@login_required
def merch_rewards_list(request):
    """Журнал выдачи раздатки студентам за каждые 5 посещённых мероприятий."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    if request.method == "POST":
        action = request.POST.get("action")
        reward = get_object_or_404(MerchReward, id=request.POST.get("reward_id"))
        if action == "claim":
            prize_given = request.POST.get("prize_given", "").strip() or "Раздатка ДАС-2"
            reward.is_claimed = True
            reward.prize_given = prize_given
            reward.issued_by = request.user
            reward.claimed_at = timezone.now()
            reward.save()
            messages.success(request, f"Раздатка выдана: {reward.student.user.full_name} ({prize_given}).")
        elif action == "unclaim":
            reward.is_claimed = False
            reward.prize_given = ""
            reward.issued_by = None
            reward.claimed_at = None
            reward.save()
            messages.info(request, "Отметка о выдаче снята.")
        return redirect("merch_rewards_list")

    status_filter = request.GET.get("status", "pending")
    rewards_qs = MerchReward.objects.select_related("student__user", "student__room", "issued_by").all()
    pending_count = rewards_qs.filter(is_claimed=False).count()

    if status_filter == "pending":
        rewards_qs = rewards_qs.filter(is_claimed=False)
    elif status_filter == "claimed":
        rewards_qs = rewards_qs.filter(is_claimed=True)

    return render(
        request,
        "community/merch_rewards.html",
        {
            "rewards": rewards_qs,
            "pending_count": pending_count,
            "status_filter": status_filter,
            "merch_presets": MERCH_PRESETS,
        },
    )

@login_required
def work_plan_list(request):
    """Список планов работы студсовета по учебным годам."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_plan":
            academic_year = request.POST.get("academic_year", "").strip() or "2026-2027"
            plan = WorkPlan.objects.create(
                academic_year=academic_year,
                created_by=request.user,
            )
            messages.success(request, f"План работы на {academic_year} уч. год создан.")
            return redirect("work_plan_detail", plan_id=plan.id)
        elif action == "delete_plan":
            if request.user.role in {"chairman", "commandant"} or request.user.is_superuser:
                WorkPlan.objects.filter(id=request.POST.get("plan_id")).delete()
                messages.info(request, "План работы удалён.")
        return redirect("work_plan_list")

    plans = WorkPlan.objects.select_related("created_by").annotate(
        items_count=Count("items")
    )
    can_delete_plan = request.user.role in {"chairman", "commandant"} or request.user.is_superuser
    return render(
        request,
        "community/work_plan_list.html",
        {"plans": plans, "can_delete_plan": can_delete_plan},
    )


@login_required
def work_plan_detail(request, plan_id):
    """Редактирование пунктов плана работы по 6 разделам."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    plan = get_object_or_404(WorkPlan, id=plan_id)

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "add_item":
            section = request.POST.get("section", WorkPlanItem.Section.CULTURAL)
            title = request.POST.get("title", "").strip()
            timeframe = request.POST.get("timeframe", "").strip() or "В течение года"
            location = request.POST.get("location", "").strip() or "ДАС №2"
            responsible = request.POST.get("responsible", "").strip() or request.user.get_role_display()
            if title and section in dict(WorkPlanItem.Section.choices):
                WorkPlanItem.objects.create(
                    plan=plan,
                    section=section,
                    title=title,
                    timeframe=timeframe,
                    location=location,
                    responsible=responsible,
                    created_by=request.user,
                )
                messages.success(request, "Мероприятие добавлено в план работы.")

        elif action == "delete_item":
            WorkPlanItem.objects.filter(id=request.POST.get("item_id"), plan=plan).delete()
            messages.info(request, "Пункт удалён из плана.")

        elif action == "update_header":
            plan.academic_year = request.POST.get("academic_year", plan.academic_year).strip() or plan.academic_year
            plan.left_approver_title = request.POST.get("left_approver_title", "").strip()
            plan.left_approver_name = request.POST.get("left_approver_name", "").strip()
            plan.right_approver_title = request.POST.get("right_approver_title", "").strip()
            plan.right_approver_name = request.POST.get("right_approver_name", "").strip()
            plan.signatories = request.POST.get("signatories", "").strip()
            plan.save()
            messages.success(request, "Реквизиты и подписи плана сохранены.")

        return redirect("work_plan_detail", plan_id=plan.id)

    # Группируем пункты по 6 разделам
    items_by_section = defaultdict(list)
    for item in plan.items.select_related("created_by").all():
        items_by_section[item.section].append(item)

    sections_data = [
        {"code": code, "label": label, "items": items_by_section.get(code, [])}
        for code, label in WorkPlanItem.Section.choices
    ]

    # Подставляем раздел по умолчанию в зависимости от роли вошедшего
    role_default_section = {
        "cultural": WorkPlanItem.Section.CULTURAL,
        "sport": WorkPlanItem.Section.SPORT,
        "sanitary": WorkPlanItem.Section.ORG,
        "elder": WorkPlanItem.Section.ORG,
        "proforg": WorkPlanItem.Section.SOCIAL,
    }.get(request.user.role, WorkPlanItem.Section.CULTURAL)

    return render(
        request,
        "community/work_plan_detail.html",
        {
            "plan": plan,
            "sections_data": sections_data,
            "section_choices": WorkPlanItem.Section.choices,
            "default_section": role_default_section,
        },
    )


@login_required
def work_plan_export_docx(request, plan_id):
    """Автогенерация официального файла .docx по шаблону плана работы ДАС."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt
    from accounts.models import DormSettings

    plan = get_object_or_404(WorkPlan, id=plan_id)
    dorm_settings = DormSettings.get_solo()
    dorm_name = dorm_settings.dorm_name if dorm_settings else "ДАС №2"
    year_start = plan.academic_year.split("-")[0].strip() if "-" in plan.academic_year else "2026"

    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Cm(1.5)
        sec.bottom_margin = Cm(1.5)
        sec.left_margin = Cm(2.0)
        sec.right_margin = Cm(1.5)

    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(11)

    # 1. Шапка СОГЛАСОВАНО / УТВЕРЖДАЮ (таблица без границ)
    hdr_table = doc.add_table(rows=1, cols=2)
    hdr_table.autofit = True
    left_cell, right_cell = hdr_table.rows[0].cells

    p_left = left_cell.paragraphs[0]
    r1 = p_left.add_run("СОГЛАСОВАНО\n")
    r1.bold = True
    p_left.add_run(
        f"{plan.left_approver_title}\n"
        f"__________ {plan.left_approver_name}\n"
        f"«__» ______________ {year_start} г."
    )

    p_right = right_cell.paragraphs[0]
    p_right.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r2 = p_right.add_run("УТВЕРЖДАЮ\n")
    r2.bold = True
    p_right.add_run(
        f"{plan.right_approver_title}\n"
        f"__________ {plan.right_approver_name}\n"
        f"«__» ______________ {year_start} г."
    )

    # 2. Заголовок документа
    title_p = doc.add_paragraph()
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_p.paragraph_format.space_before = Pt(14)
    title_p.paragraph_format.space_after = Pt(10)
    t_run = title_p.add_run(f"План работы Студенческого Совета {dorm_name} на {plan.academic_year} уч. год")
    t_run.bold = True
    t_run.font.size = Pt(14)

    # 3. Шесть разделов с таблицами
    items_by_section = defaultdict(list)
    for item in plan.items.all():
        items_by_section[item.section].append(item)

    col_widths = [Cm(1.3), Cm(6.5), Cm(3.2), Cm(3.2), Cm(3.3)]

    for code, label in WorkPlanItem.Section.choices:
        sec_items = items_by_section.get(code, [])
        if not sec_items:
            continue

        sec_p = doc.add_paragraph()
        sec_p.paragraph_format.space_before = Pt(10)
        sec_p.paragraph_format.space_after = Pt(4)
        s_run = sec_p.add_run(label)
        s_run.bold = True
        s_run.font.size = Pt(12)

        table = doc.add_table(rows=1, cols=5)
        table.style = "Table Grid"
        headers = ["№ п/п", "Наименование мероприятия", "Сроки проведения", "Место проведения", "Ответственные"]
        for i, text in enumerate(headers):
            cell = table.rows[0].cells[i]
            cell.width = col_widths[i]
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run(text)
            run.bold = True
            run.font.size = Pt(10)

        for idx, item in enumerate(sec_items, start=1):
            row_cells = table.add_row().cells
            values = [str(idx), item.title, item.timeframe, item.location, item.responsible]
            for i, val in enumerate(values):
                row_cells[i].width = col_widths[i]
                p = row_cells[i].paragraphs[0]
                if i == 0:
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = p.add_run(val)
                run.font.size = Pt(10)

    # 4. Примечание и подписи внизу
    note_p = doc.add_paragraph()
    note_p.paragraph_format.space_before = Pt(12)
    n_run = note_p.add_run(f"*В плане работы Студенческого Совета {dorm_name} возможны изменения.")
    n_run.italic = True
    n_run.font.size = Pt(10)

    sig_lines = [line.strip() for line in plan.signatories.splitlines() if line.strip()]
    if sig_lines:
        sig_table = doc.add_table(rows=len(sig_lines), cols=2)
        for row_idx, line in enumerate(sig_lines):
            parts = [p.strip() for p in line.split("|", 1)]
            left_txt = parts[0]
            right_txt = parts[1] if len(parts) > 1 else ""
            sig_table.rows[row_idx].cells[0].paragraphs[0].add_run(left_txt)
            p_r = sig_table.rows[row_idx].cells[1].paragraphs[0]
            p_r.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            p_r.add_run(f"______________  {right_txt}")

    buf = BytesIO()
    doc.save(buf)
    buf.seek(0)

    safe_year = plan.academic_year.replace(" ", "_").replace("/", "-")
    response = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Disposition"] = f'attachment; filename="Plan_raboty_{safe_year}.docx"'
    return response