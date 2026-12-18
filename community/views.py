import json
import logging
import random
import secrets
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import FileResponse, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from accounts.models import AuditLog, Sector, StudentProfile, User
from accounts.utils import log_audit

from .models import (
    BoardPost,
    Budget,
    BudgetItem,
    CouncilMember,
    DashboardPoll,
    DashboardPollOption,
    DashboardPollVote,
    DirectMessage,
    ElectionBallot,
    ElectionCandidate,
    ElectionConference,
    ElectionPoll,
    ElectionVoter,
    Event,
    EventAttendance,
    EventRaffleWinner,
    InfoArticle,
    Initiative,
    InitiativeVote,
    MerchReward,
    NewsPost,
    NormativeDocument,
    Notification,
    QuizAnswer,
    QuizQuestion,
    WorkPlan,
    WorkPlanItem,
)
from .vk_bot import handle_vk_message, is_duplicate_event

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
    """Если студент достиг N, 2N, 3N... мероприятий — создаёт право на раздатку и шлёт уведомление."""
    from accounts.models import DormSettings

    settings_obj = DormSettings.get_solo()
    step = max(1, settings_obj.merch_milestone_step if settings_obj else 5)
    total_attended = EventAttendance.objects.filter(student=student).count()

    for milestone in range(step, total_attended + 1, step):
        _, created = MerchReward.objects.get_or_create(
            student=student,
            milestone=milestone,
        )
        if created:
            Notification.objects.create(
                recipient=student.user,
                sender=actor,
                category=Notification.Category.EVENT,
                title=f"Вы заработали подарок! ({milestone} мероприятий)",
                message=(
                    f"Поздравляем! Вы собрали {milestone} отметок за посещение мероприятий. "
                    "Подойдите к профоргу или культоргу студсовета, чтобы забрать фирменную раздатку."
                ),
            )
            from .gateway import send_external_notification

            send_external_notification(
                student.user,
                f"Вы заработали подарок! ({milestone} мероприятий)",
                f"Поздравляем! Вы собрали {milestone} отметок за посещение мероприятий. Подойдите в студсовет за раздаткой.",
                category=Notification.Category.EVENT,
            )


def _can_create_event(user):
    return (
        user.role in {"cultural", "sport", "sanitary", "chairman", "commandant"}
        or user.is_superuser
    )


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
            messages.info(
                request, "Пост закреплён." if post.is_pinned else "Пост откреплён."
            )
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
        visible_ids = [
            int(x) for x in request.POST.getlist("visible_students") if x.isdigit()
        ]
        checked_ids = {int(x) for x in request.POST.getlist("students") if x.isdigit()}

        existing_map = {
            a.student_id: a
            for a in EventAttendance.objects.filter(
                event=event, student_id__in=visible_ids
            )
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

        rows.append(
            {
                "student": s,
                "is_present": is_present,
                "points": pts,
                "via_qr": via_qr,
            }
        )

    if sort_by == "name":
        rows.sort(key=lambda r: r["student"].user.full_name.lower())
    elif sort_by == "present_first":
        rows.sort(
            key=lambda r: (not r["is_present"], r["student"].user.full_name.lower())
        )
    elif sort_by == "points":
        rows.sort(
            key=lambda r: (
                -r["points"] if r["is_present"] else 1,
                r["student"].user.full_name.lower(),
            )
        )
    else:
        rows.sort(
            key=lambda r: (
                r["student"].room.number if r["student"].room else "9999",
                r["student"].user.full_name.lower(),
            )
        )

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
        return HttpResponseForbidden(
            "Доступ только для профорга, председателя и коменданта."
        )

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
        return HttpResponseForbidden(
            "Доступ только для профорга, председателя и коменданта."
        )

    budget = get_object_or_404(
        Budget.objects.select_related("created_by", "event"), id=budget_id
    )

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
                unit_price = Decimal(
                    str(request.POST.get("unit_price") or "0").replace(",", ".")
                )
            except InvalidOperation:
                unit_price = Decimal(0)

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
            item = get_object_or_404(
                BudgetItem, id=request.POST.get("item_id"), budget=budget
            )
            new_status = request.POST.get("status")
            if new_status in dict(BudgetItem.Status.choices):
                item.status = new_status
                item.save()

        elif action == "delete_item":
            BudgetItem.objects.filter(
                id=request.POST.get("item_id"), budget=budget
            ).delete()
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
    return user.role not in {"student", "watchman"} or user.is_superuser


@login_required
def messages_hub(request):
    can_broadcast = _can_broadcast(request.user)

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "mark_all_read":
            Notification.objects.filter(recipient=request.user, is_read=False).update(
                is_read=True
            )
            return redirect("messages_hub")

        if action == "mark_read":
            notif_id = request.POST.get("notif_id")
            Notification.objects.filter(id=notif_id, recipient=request.user).update(
                is_read=True
            )
            return redirect("messages_hub")

        if action == "broadcast" and can_broadcast:
            target = request.POST.get("target")
            category = request.POST.get("category", Notification.Category.INFO)
            title = request.POST.get("title", "").strip()
            text = request.POST.get("message", "").strip()

            if title and text:
                recipients = User.objects.none()
                if target == "all":
                    recipients = User.objects.filter(is_active=True).exclude(
                        id=request.user.id
                    )
                elif target == "sector":
                    sector_id = request.POST.get("sector_id")
                    if sector_id:
                        recipients = User.objects.filter(
                            student_profile__room__sector_id=sector_id,
                            student_profile__is_evicted=False,
                        ).distinct()
                elif target == "user":
                    user_id = (request.POST.get("user_id") or "").strip()
                    if not user_id.isdigit():
                        messages.error(request, "Выберите получателя из списка.")
                        return redirect("messages_hub")
                    recipients = User.objects.filter(id=int(user_id), is_active=True)
                    if not recipients.exists():
                        messages.error(request, "Получатель не найден.")
                        return redirect("messages_hub")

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
                from .gateway import send_external_notification

                vk_sent = 0
                for u in recipients:
                    if u.vk_id and send_external_notification(
                        u, title, text, category=category
                    ):
                        vk_sent += 1
                extra = f", продублировано в ВК: {vk_sent}" if vk_sent else ""
                messages.success(
                    request, f"Рассылка отправлена ({len(notifs)} чел.{extra})."
                )
            return redirect("messages_hub")

    notifications = Notification.objects.select_related("sender").filter(
        recipient=request.user
    )[:50]
    sectors = Sector.objects.all()
    all_users = (
        User.objects.filter(is_active=True)
        .exclude(id=request.user.id)
        .select_related("student_profile__room")
        .order_by("last_name", "first_name")
    )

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
    all_my_msgs = (
        DirectMessage.objects.filter(Q(sender=request.user) | Q(recipient=request.user))
        .select_related(
            "sender",
            "recipient",
            "sender__student_profile__room",
            "recipient__student_profile__room",
        )
        .order_by("-created_at")
    )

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
                "QR-регистрация открыта."
                if event.qr_checkin_open
                else "QR-регистрация закрыта.",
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
    return JsonResponse(
        {
            "total_count": attendances.count(),
            "qr_count": attendances.filter(via_qr=True).count(),
            "recent": recent,
        }
    )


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
    elif (
        not profile
        or profile.is_evicted
        or profile.approval_status != StudentProfile.ApprovalStatus.APPROVED
    ):
        error = "Отметка доступна только одобренным проживающим студентам."
    else:
        already_marked = EventAttendance.objects.filter(
            event=event, student=profile
        ).exists()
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
                EventRaffleWinner.objects.filter(event=event).values_list(
                    "student_id", flat=True
                )
            )
            eligible = list(
                EventAttendance.objects.filter(event=event)
                .exclude(student_id__in=won_ids)
                .select_related("student__user", "student__room")
            )
            if not eligible:
                return JsonResponse(
                    {"error": "Нет доступных участников для розыгрыша."}, status=400
                )

            chosen = random.choice(eligible)
            win = EventRaffleWinner.objects.create(
                event=event,
                student=chosen.student,
                award_type=EventRaffleWinner.AwardType.RAFFLE,
                prize=prize,
                quantity=quantity,
                drawn_by=request.user,
            )
            return JsonResponse(
                {
                    "id": win.id,
                    "name": chosen.student.user.full_name,
                    "room": chosen.student.room.number if chosen.student.room else "—",
                    "group": chosen.student.group_number or "—",
                    "prize": win.prize,
                    "quantity": win.quantity,
                    "award_label": win.get_award_type_display(),
                    "remaining": len(eligible) - 1,
                }
            )

        elif action == "add_manual":
            student_id = request.POST.get("student_id")
            award_type = request.POST.get(
                "award_type", EventRaffleWinner.AwardType.PLACE
            )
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
                messages.success(
                    request,
                    f"Награда оформлена: {student.user.full_name} — {prize} ({quantity} шт.).",
                )
            return redirect("event_raffle", event_id=event.id)

        elif action == "export_to_budget":
            winners_qs = EventRaffleWinner.objects.filter(event=event)
            if not winners_qs.exists():
                messages.warning(
                    request, "Нет записей о выданной раздатке для переноса в смету."
                )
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
            messages.success(
                request,
                "Ведомость перенесена в «Сметы» — осталось при желании указать цены за единицу.",
            )
            return redirect("budget_detail", budget_id=budget.id)

        elif action == "delete_winner":
            EventRaffleWinner.objects.filter(
                id=request.POST.get("winner_id"), event=event
            ).delete()
            messages.info(request, "Запись удалена.")
            return redirect("event_raffle", event_id=event.id)

        elif action == "reset_raffle":
            EventRaffleWinner.objects.filter(event=event).delete()
            messages.info(request, "Список победителей очищен.")
            return redirect("event_raffle", event_id=event.id)

    winners = EventRaffleWinner.objects.filter(event=event).select_related(
        "student__user", "student__room"
    )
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
            prize_given = (
                request.POST.get("prize_given", "").strip() or "Раздатка ДАС-2"
            )
            reward.is_claimed = True
            reward.prize_given = prize_given
            reward.issued_by = request.user
            reward.claimed_at = timezone.now()
            reward.save()
            messages.success(
                request,
                f"Раздатка выдана: {reward.student.user.full_name} ({prize_given}).",
            )
        elif action == "unclaim":
            reward.is_claimed = False
            reward.prize_given = ""
            reward.issued_by = None
            reward.claimed_at = None
            reward.save()
            messages.info(request, "Отметка о выдаче снята.")
        return redirect("merch_rewards_list")

    status_filter = request.GET.get("status", "pending")
    rewards_qs = MerchReward.objects.select_related(
        "student__user", "student__room", "issued_by"
    ).all()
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
        elif action == "delete_plan" and (
            request.user.role in {"chairman", "commandant"}
            or request.user.is_superuser
        ):
            WorkPlan.objects.filter(id=request.POST.get("plan_id")).delete()
            messages.info(request, "План работы удалён.")
        return redirect("work_plan_list")

    plans = WorkPlan.objects.select_related("created_by").annotate(
        items_count=Count("items")
    )
    can_delete_plan = (
        request.user.role in {"chairman", "commandant"} or request.user.is_superuser
    )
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
            responsible = (
                request.POST.get("responsible", "").strip()
                or request.user.get_role_display()
            )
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
            WorkPlanItem.objects.filter(
                id=request.POST.get("item_id"), plan=plan
            ).delete()
            messages.info(request, "Пункт удалён из плана.")

        elif action == "update_header":
            plan.academic_year = (
                request.POST.get("academic_year", plan.academic_year).strip()
                or plan.academic_year
            )
            plan.left_approver_title = request.POST.get(
                "left_approver_title", ""
            ).strip()
            plan.left_approver_name = request.POST.get("left_approver_name", "").strip()
            plan.right_approver_title = request.POST.get(
                "right_approver_title", ""
            ).strip()
            plan.right_approver_name = request.POST.get(
                "right_approver_name", ""
            ).strip()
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
    year_start = (
        plan.academic_year.split("-")[0].strip()
        if "-" in plan.academic_year
        else "2026"
    )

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
    t_run = title_p.add_run(
        f"План работы Студенческого Совета {dorm_name} на {plan.academic_year} уч. год"
    )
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
        headers = [
            "№ п/п",
            "Наименование мероприятия",
            "Сроки проведения",
            "Место проведения",
            "Ответственные",
        ]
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
            values = [
                str(idx),
                item.title,
                item.timeframe,
                item.location,
                item.responsible,
            ]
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
    n_run = note_p.add_run(
        f"*В плане работы Студенческого Совета {dorm_name} возможны изменения."
    )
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
    response["Content-Disposition"] = (
        f'attachment; filename="Plan_raboty_{safe_year}.docx"'
    )
    return response


def _can_manage_ovk(user):
    return user.role in {"chairman", "commandant", "secretary"} or user.is_superuser


def _can_user_vote_in_poll(user, poll):
    """Проверяет, имеет ли пользователь право голосовать в конкретном бюллетене."""
    profile = getattr(user, "student_profile", None)
    if (
        not profile
        or profile.is_evicted
        or profile.approval_status != StudentProfile.ApprovalStatus.APPROVED
    ):
        return False, "Голосовать могут только одобренные проживающие студенты."
    if poll.sector_id and (
        not profile.room or profile.room.sector_id != poll.sector_id
    ):
        return (
            False,
            f"Голосование только для избирателей участка «{poll.sector.name}».",
        )
    return True, ""


def _build_poll_results(poll):
    """Считает голоса и проценты по анонимным бюллетеням."""
    counts = dict(
        ElectionBallot.objects.filter(poll=poll)
        .values_list("candidate_id")
        .annotate(cnt=Count("id"))
    )
    total_votes = sum(counts.values())
    rows = []
    for cand in poll.candidates.all():
        votes = counts.get(cand.id, 0)
        pct = round((votes / total_votes) * 100, 1) if total_votes else 0
        rows.append({"candidate": cand, "votes": votes, "percent": pct})
    rows.sort(key=lambda r: r["votes"], reverse=True)
    winner = rows[0] if rows and rows[0]["votes"] > 0 else None
    return rows, total_votes, winner


@login_required
def ovk_hub(request):
    """Публичная страница голосования ОВК для студентов (видна только при включённом тумблере)."""
    can_manage = _can_manage_ovk(request.user)
    conference = ElectionConference.objects.filter(is_visible=True).first()

    if not conference:
        if can_manage:
            return redirect("ovk_manage")
        return HttpResponseForbidden(
            "Отчётно-выборная конференция сейчас не проводится."
        )

    if request.method == "POST":
        if not conference.is_voting_open:
            messages.error(request, "Голосование сейчас закрыто.")
            return redirect("ovk_hub")

        poll = get_object_or_404(
            ElectionPoll, id=request.POST.get("poll_id"), conference=conference
        )
        candidate = get_object_or_404(
            ElectionCandidate, id=request.POST.get("candidate_id"), poll=poll
        )

        if not poll.is_open:
            messages.error(request, "Этот бюллетень закрыт.")
            return redirect("ovk_hub")

        allowed, reason = _can_user_vote_in_poll(request.user, poll)
        if not allowed:
            messages.error(request, reason)
            return redirect("ovk_hub")

        if ElectionVoter.objects.filter(poll=poll, user=request.user).exists():
            messages.warning(request, "Вы уже проголосовали по этому вопросу.")
            return redirect("ovk_hub")

        # Атомарно сохраняем факт участия и отдельный анонимный бюллетень
        with transaction.atomic():
            ElectionVoter.objects.create(poll=poll, user=request.user)
            ElectionBallot.objects.create(poll=poll, candidate=candidate)

        messages.success(
            request, f"Ваш анонимный голос по вопросу «{poll.title}» учтён!"
        )
        return redirect("ovk_hub")

    voted_poll_ids = set(
        ElectionVoter.objects.filter(
            poll__conference=conference, user=request.user
        ).values_list("poll_id", flat=True)
    )

    polls_data = []
    for poll in (
        conference.polls.select_related("sector").prefetch_related("candidates").all()
    ):
        allowed, reason = _can_user_vote_in_poll(request.user, poll)
        already_voted = poll.id in voted_poll_ids
        results_rows, total_votes, winner = _build_poll_results(poll)
        show_results = conference.results_published or can_manage

        polls_data.append(
            {
                "poll": poll,
                "allowed": allowed,
                "reason": reason,
                "already_voted": already_voted,
                "results": results_rows if show_results else [],
                "total_votes": total_votes,
                "winner": winner if show_results else None,
                "show_results": show_results,
            }
        )

    return render(
        request,
        "community/ovk_hub.html",
        {
            "conference": conference,
            "polls_data": polls_data,
            "can_manage": can_manage,
        },
    )


@login_required
def ovk_manage(request, conf_id=None):
    """Панель управления ОВК: создание конференции, кворум 2/3, бюллетени, кандидаты и тумблеры."""
    if not _can_manage_ovk(request.user):
        return HttpResponseForbidden(
            "Доступ только для председателя, секретаря и коменданта."
        )

    conferences = ElectionConference.objects.all()
    conference = (
        get_object_or_404(ElectionConference, id=conf_id)
        if conf_id
        else conferences.first()
    )

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "create_conference":
            title = (
                request.POST.get("title", "").strip()
                or "Отчётно-выборная конференция ДАС № 2"
            )
            conf_date = request.POST.get("date") or date.today()
            total_del = max(1, int(request.POST.get("total_delegates") or 30))
            new_conf = ElectionConference.objects.create(
                title=title,
                date=conf_date,
                total_delegates=total_del,
                created_by=request.user,
            )
            messages.success(request, f"Конференция «{title}» создана.")
            return redirect("ovk_manage_detail", conf_id=new_conf.id)

        if not conference:
            return redirect("ovk_manage")

        conf_url = reverse("ovk_manage_detail", args=[conference.id])

        if action == "update_conference":
            conference.title = (
                request.POST.get("title", conference.title).strip() or conference.title
            )
            conference.location = request.POST.get("location", "").strip()
            conference.total_delegates = max(
                1, int(request.POST.get("total_delegates") or 1)
            )
            conference.present_delegates = max(
                0, int(request.POST.get("present_delegates") or 0)
            )
            conference.guests = request.POST.get("guests", "").strip()
            conference.agenda = request.POST.get("agenda", "").strip()
            conference.save()
            messages.success(request, "Данные конференции и кворум обновлены.")

        elif action == "toggle_visible":
            if not conference.is_visible:
                # Выключаем остальные, чтобы активной была только одна ОВК
                ElectionConference.objects.exclude(id=conference.id).update(
                    is_visible=False
                )
                conference.is_visible = True
            else:
                conference.is_visible = False
                conference.is_voting_open = False
            conference.save(update_fields=["is_visible", "is_voting_open"])
            messages.info(
                request,
                "Вкладка «ОВК» включена в меню для всех студентов."
                if conference.is_visible
                else "Вкладка «ОВК» скрыта из меню.",
            )

        elif action == "toggle_voting":
            conference.is_voting_open = not conference.is_voting_open
            if conference.is_voting_open and not conference.is_visible:
                ElectionConference.objects.exclude(id=conference.id).update(
                    is_visible=False
                )
                conference.is_visible = True
            conference.save(update_fields=["is_visible", "is_voting_open"])
            messages.info(
                request,
                "Голосование ОТКРЫТО."
                if conference.is_voting_open
                else "Голосование ЗАКРЫТО.",
            )

        elif action == "toggle_results":
            conference.results_published = not conference.results_published
            conference.save(update_fields=["results_published"])
            messages.info(
                request,
                "Итоги опубликованы для студентов."
                if conference.results_published
                else "Итоги скрыты (видны только комиссии).",
            )

        elif action == "add_poll":
            poll_title = request.POST.get("poll_title", "").strip()
            sector_id = request.POST.get("sector_id") or None
            preset = request.POST.get("preset", "")
            if poll_title:
                sector = (
                    Sector.objects.filter(id=sector_id).first() if sector_id else None
                )
                poll = ElectionPoll.objects.create(
                    conference=conference,
                    title=poll_title,
                    sector=sector,
                )
                if preset == "yes_no":
                    for opt in ["За", "Против", "Воздержался"]:
                        ElectionCandidate.objects.create(poll=poll, name=opt)
                messages.success(request, f"Бюллетень «{poll_title}» добавлен.")
                return redirect(f"{conf_url}#pollBody{poll.id}")

        elif action == "delete_poll":
            ElectionPoll.objects.filter(
                id=request.POST.get("poll_id"), conference=conference
            ).delete()
            messages.info(request, "Бюллетень удалён.")

        elif action == "add_candidate":
            poll = get_object_or_404(
                ElectionPoll, id=request.POST.get("poll_id"), conference=conference
            )
            cand_name = request.POST.get("cand_name", "").strip()
            cand_desc = request.POST.get("cand_desc", "").strip()
            if cand_name:
                ElectionCandidate.objects.create(
                    poll=poll, name=cand_name, description=cand_desc
                )
                messages.success(request, f"Кандидат «{cand_name}» добавлен.")
            return redirect(f"{conf_url}#pollBody{poll.id}")

        elif action == "delete_candidate":
            candidate = (
                ElectionCandidate.objects.filter(
                    id=request.POST.get("candidate_id"), poll__conference=conference
                )
                .select_related("poll")
                .first()
            )
            if candidate:
                poll_id = candidate.poll_id
                candidate.delete()
                return redirect(f"{conf_url}#pollBody{poll_id}")

        elif action == "appoint_winner":
            if not _can_manage_council(request.user):
                messages.error(
                    request,
                    "Назначать в студсовет могут только председатель и комендант.",
                )
                return redirect(conf_url)
            user_id = request.POST.get("user_id")
            role_code = request.POST.get("role_code", User.Role.ELDER)
            poll = get_object_or_404(
                ElectionPoll, id=request.POST.get("poll_id"), conference=conference
            )
            target_user = User.objects.filter(id=user_id).first()
            if target_user and role_code in COUNCIL_ROLE_CODES:
                _assign_council_member(
                    user=target_user,
                    role_code=role_code,
                    sector=poll.sector,
                )
                messages.success(
                    request,
                    f"По итогам ОВК {target_user.full_name} назначен(а): {target_user.get_role_display()}! Карточка в «Инфо» обновлена.",
                )
            return redirect(f"{conf_url}#pollBody{poll.id}")

        return redirect(conf_url)

    polls_summary = []
    if conference:
        for poll in (
            conference.polls.select_related("sector")
            .prefetch_related("candidates")
            .all()
        ):
            results_rows, total_votes, winner = _build_poll_results(poll)
            polls_summary.append(
                {
                    "poll": poll,
                    "results": results_rows,
                    "total_votes": total_votes,
                    "winner": winner,
                }
            )

    all_students_users = list(
        User.objects.filter(is_active=True)
        .exclude(role__in=[User.Role.COMMANDANT, User.Role.MANAGER])
        .select_related("student_profile__room")
        .order_by("last_name", "first_name")
    )
    for item in polls_summary:
        matched_user_id = None
        if item["winner"]:
            w_name = item["winner"]["candidate"].name.strip().lower()
            for u in all_students_users:
                if w_name and (
                    w_name in u.full_name.lower() or u.full_name.lower() in w_name
                ):
                    matched_user_id = u.id
                    break
        item["matched_user_id"] = matched_user_id

    return render(
        request,
        "community/ovk_manage.html",
        {
            "conferences": conferences,
            "conference": conference,
            "polls_summary": polls_summary,
            "sectors": Sector.objects.all(),
            "today": date.today(),
            "all_students_users": all_students_users,
            "council_role_choices": COUNCIL_ROLE_CHOICES,
            "can_manage_council": _can_manage_council(request.user),
        },
    )


@login_required
def ovk_protocol_docx(request, conf_id):
    """Автогенерация официального протокола ОВК в формате .docx."""
    if not _can_manage_ovk(request.user):
        return HttpResponseForbidden(
            "Доступ только для председателя, секретаря и коменданта."
        )

    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    from accounts.models import DormSettings

    conference = get_object_or_404(ElectionConference, id=conf_id)
    dorm_settings = DormSettings.get_solo()
    dorm_name = dorm_settings.dorm_name if dorm_settings else "ДАС № 2"
    uni_name = dorm_settings.university_name if dorm_settings else "ФГБОУ ВО «КНИТУ»"

    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Cm(2.0)
        sec.bottom_margin = Cm(2.0)
        sec.left_margin = Cm(2.5)
        sec.right_margin = Cm(1.5)

    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)

    # Шапка протокола
    p_uni = doc.add_paragraph(uni_name)
    p_uni.alignment = WD_ALIGN_PARAGRAPH.CENTER

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_before = Pt(8)
    p_title.paragraph_format.space_after = Pt(6)
    r_title = p_title.add_run(f"ПРОТОКОЛ № {conference.id}\n{conference.title}")
    r_title.bold = True
    r_title.font.size = Pt(14)

    # Дата и место
    meta_table = doc.add_table(rows=1, cols=2)
    meta_table.rows[0].cells[0].paragraphs[0].add_run(
        f"Место проведения: {conference.location}"
    )
    p_dt = meta_table.rows[0].cells[1].paragraphs[0]
    p_dt.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p_dt.add_run(f"Дата: {conference.date.strftime('%d.%m.%Y')} г.")

    # Кворум 2/3
    quorum_text = "имеется" if conference.has_quorum else "отсутствует"
    p_q = doc.add_paragraph()
    p_q.paragraph_format.space_before = Pt(10)
    rq = p_q.add_run("Присутствуют: ")
    rq.bold = True
    p_q.add_run(
        f"{conference.present_delegates} чел. от общего числа делегатов, составляющих {conference.total_delegates} чел. "
        f"Кворум 2/3 (не менее {conference.quorum_required} чел.) для работы конференции {quorum_text}."
    )

    # Приглашённые
    guest_lines = [g.strip() for g in conference.guests.splitlines() if g.strip()]
    if guest_lines:
        p_g = doc.add_paragraph()
        rg = p_g.add_run("На конференцию приглашены:")
        rg.bold = True
        for idx, g in enumerate(guest_lines, start=1):
            doc.add_paragraph(f"{idx}. {g}")

    # Повестка дня
    agenda_lines = [a.strip() for a in conference.agenda.splitlines() if a.strip()]
    if agenda_lines:
        p_a = doc.add_paragraph()
        p_a.paragraph_format.space_before = Pt(6)
        ra = p_a.add_run("Повестка дня конференции:")
        ra.bold = True
        for line in agenda_lines:
            doc.add_paragraph(line)

    # Итоги закрытого анонимного голосования
    p_res = doc.add_paragraph()
    p_res.paragraph_format.space_before = Pt(10)
    rr = p_res.add_run("Результаты закрытого (анонимного) электронного голосования:")
    rr.bold = True

    for idx, poll in enumerate(
        conference.polls.select_related("sector").prefetch_related("candidates").all(),
        start=1,
    ):
        results_rows, total_votes, winner = _build_poll_results(poll)
        scope = poll.sector.name if poll.sector else f"Весь {dorm_name}"

        p_poll = doc.add_paragraph()
        p_poll.paragraph_format.space_before = Pt(8)
        rp = p_poll.add_run(f"Вопрос {idx}. {poll.title}")
        rp.bold = True
        p_poll.add_run(f" (избиратели: {scope}; проголосовало: {total_votes} чел.)")

        table = doc.add_table(rows=1, cols=3)
        table.style = "Table Grid"
        headers = ["Кандидат / Вариант", "Голосов", "Доля (%)"]
        for i, text in enumerate(headers):
            p = table.rows[0].cells[i].paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run(text)
            run.bold = True
            run.font.size = Pt(11)

        for row in results_rows:
            cells = table.add_row().cells
            cells[0].paragraphs[0].add_run(row["candidate"].name)
            p_v = cells[1].paragraphs[0]
            p_v.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_v.add_run(str(row["votes"]))
            p_p = cells[2].paragraphs[0]
            p_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_p.add_run(f"{row['percent']}%")

        p_dec = doc.add_paragraph()
        p_dec.paragraph_format.space_before = Pt(4)
        rd = p_dec.add_run("Постановили: ")
        rd.bold = True
        if winner:
            p_dec.add_run(
                f"по итогам закрытого голосования большинством голосов ({winner['votes']} из {total_votes}, {winner['percent']}%) "
                f"утвердить выбор «{winner['candidate'].name}»."
            )
        else:
            p_dec.add_run("голосов не подано, решение не принято.")

    # Подписи
    p_end = doc.add_paragraph(
        "На этом повестка дня исчерпана. Отчётно-выборная конференция объявляется завершённой."
    )
    p_end.paragraph_format.space_before = Pt(14)

    sig_table = doc.add_table(rows=2, cols=2)
    sig_table.rows[0].cells[0].paragraphs[0].add_run("Председатель конференции:")
    sig_table.rows[0].cells[1].paragraphs[0].add_run(
        "______________ / ___________________"
    )
    sig_table.rows[1].cells[0].paragraphs[0].add_run("Секретарь конференции:")
    sig_table.rows[1].cells[1].paragraphs[0].add_run(
        "______________ / ___________________"
    )

    buf = BytesIO()
    doc.save(buf)
    size = buf.tell()
    buf.seek(0)

    response = FileResponse(
        buf,
        as_attachment=True,
        filename=f"Protokol_OVK_{conference.date.strftime('%Y-%m-%d')}.docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Length"] = str(size)
    response["Cache-Control"] = "no-store"
    return response


def get_today_quiz_question():
    """Возвращает единый «Вопрос дня» для всего студсовета на сегодняшнюю дату."""
    active_ids = list(
        QuizQuestion.objects.filter(is_active=True).values_list("id", flat=True)
    )
    if not active_ids:
        return None
    idx = date.today().toordinal() % len(active_ids)
    return QuizQuestion.objects.filter(id=active_ids[idx]).first()


@login_required
def daily_quiz_answer(request):
    """Обработка ответа члена СС на «Вопрос дня» с Главной или из Правовухи."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden(
            "Тесты доступны только для студсовета и администрации."
        )

    if request.method == "POST":
        today = date.today()
        question = get_object_or_404(QuizQuestion, id=request.POST.get("question_id"))
        selected = request.POST.get("selected_option", "").strip().upper()

        if (
            selected in {"A", "B", "C", "D"}
            and not QuizAnswer.objects.filter(
                user=request.user, answered_date=today
            ).exists()
        ):
            is_correct = selected == question.correct_option
            QuizAnswer.objects.create(
                user=request.user,
                question=question,
                selected_option=selected,
                is_correct=is_correct,
            )
            if is_correct:
                messages.success(
                    request, "Верно! +1 балл в месячный рейтинг знатоков Правовухи."
                )
            else:
                messages.warning(
                    request,
                    f"Неверно. Правильный ответ: {question.correct_option}. {question.explanation}",
                )

    next_url = request.POST.get("next") or "dashboard"
    return redirect(next_url)


@login_required
def pravovukha_hub(request):
    """Нормативная база (шпаргалка + файлы) и рейтинг месяца по тестам СС."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    can_edit = (
        request.user.role in {"chairman", "commandant", "proforg", "secretary"}
        or request.user.is_superuser
    )

    if request.method == "POST" and can_edit:
        action = request.POST.get("action")
        if action == "add_doc":
            title = request.POST.get("title", "").strip()
            category = request.POST.get("category", NormativeDocument.Category.LAW)
            doc_number = request.POST.get("doc_number", "").strip()
            summary = request.POST.get("summary", "").strip()
            doc_file = request.FILES.get("file")
            if title and summary:
                NormativeDocument.objects.create(
                    category=category,
                    title=title,
                    doc_number=doc_number,
                    summary=summary,
                    file=doc_file,
                )
                messages.success(request, "Документ добавлен в нормативную базу.")
        elif action == "delete_doc":
            NormativeDocument.objects.filter(id=request.POST.get("doc_id")).delete()
            messages.info(request, "Документ удалён.")
        elif action == "add_question":
            q_text = request.POST.get("question_text", "").strip()
            topic = request.POST.get("topic", "Правовуха").strip() or "Правовуха"
            opt_a = request.POST.get("option_a", "").strip()
            opt_b = request.POST.get("option_b", "").strip()
            opt_c = request.POST.get("option_c", "").strip()
            opt_d = request.POST.get("option_d", "").strip()
            correct = request.POST.get("correct_option", "A")
            explanation = request.POST.get("explanation", "").strip()
            if q_text and opt_a and opt_b and opt_c:
                QuizQuestion.objects.create(
                    topic=topic,
                    question_text=q_text,
                    option_a=opt_a,
                    option_b=opt_b,
                    option_c=opt_c,
                    option_d=opt_d,
                    correct_option=correct,
                    explanation=explanation,
                )
                messages.success(request, "Вопрос добавлен в банк тестов.")
        return redirect("pravovukha_hub")

    # Поиск и фильтр по нормативным документам
    q = request.GET.get("q", "").strip()
    cat = request.GET.get("category", "")
    docs_qs = NormativeDocument.objects.all()
    if cat:
        docs_qs = docs_qs.filter(category=cat)
    if q:
        q_lower = q.lower()
        docs = [
            d
            for d in docs_qs
            if q_lower in f"{d.title} {d.doc_number} {d.summary}".lower()
        ]
    else:
        docs = list(docs_qs)

    # Итоги месяца по тестам СС
    today = date.today()
    month_answers = QuizAnswer.objects.filter(
        answered_date__year=today.year,
        answered_date__month=today.month,
    ).select_related("user")

    stats_map = {}
    for ans in month_answers:
        entry = stats_map.setdefault(
            ans.user_id, {"user": ans.user, "correct": 0, "total": 0}
        )
        entry["total"] += 1
        if ans.is_correct:
            entry["correct"] += 1

    leaderboard = []
    for entry in stats_map.values():
        entry["accuracy"] = (
            round((entry["correct"] / entry["total"]) * 100) if entry["total"] else 0
        )
        leaderboard.append(entry)
    leaderboard.sort(
        key=lambda x: (x["correct"], x["accuracy"], x["total"]), reverse=True
    )

    today_q = get_today_quiz_question()
    today_answer = QuizAnswer.objects.filter(
        user=request.user, answered_date=today
    ).first()

    return render(
        request,
        "community/pravovukha.html",
        {
            "docs": docs,
            "categories": NormativeDocument.Category.choices,
            "selected_category": cat,
            "q": q,
            "can_edit": can_edit,
            "leaderboard": leaderboard,
            "today_question": today_q,
            "today_answer": today_answer,
            "total_questions": QuizQuestion.objects.filter(is_active=True).count(),
            "current_month": today.strftime("%m.%Y"),
        },
    )


@login_required
def dashboard_poll_vote(request, poll_id):
    """Голосование студента в опросе прямо с Главной страницы."""
    if request.method == "POST":
        poll = get_object_or_404(DashboardPoll, id=poll_id, is_active=True)
        option = get_object_or_404(
            DashboardPollOption, id=request.POST.get("option_id"), poll=poll
        )
        _, created = DashboardPollVote.objects.get_or_create(
            poll=poll,
            user=request.user,
            defaults={"option": option},
        )
        if created:
            messages.success(request, "Ваш голос в опросе учтён!")
        else:
            messages.info(request, "Вы уже голосовали в этом опросе.")
    return redirect("dashboard")


@login_required
def polls_manage(request):
    """Создание и итоги опросников на Главной (+ случайный выбор победителя для раздатки)."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    lucky_winner = None

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_poll":
            title = request.POST.get("title", "").strip()
            description = request.POST.get("description", "").strip()
            raw_options = request.POST.get("options", "")
            options_list = [
                line.strip() for line in raw_options.splitlines() if line.strip()
            ]
            if title and len(options_list) >= 2:
                poll = DashboardPoll.objects.create(
                    title=title,
                    description=description,
                    created_by=request.user,
                )
                for text in options_list:
                    DashboardPollOption.objects.create(poll=poll, text=text)
                messages.success(request, f"Опрос «{title}» опубликован на Главной.")
            else:
                messages.warning(
                    request, "Укажите заголовок и минимум 2 варианта ответа."
                )
            return redirect("polls_manage")

        elif action == "toggle_active":
            poll = get_object_or_404(DashboardPoll, id=request.POST.get("poll_id"))
            poll.is_active = not poll.is_active
            poll.save(update_fields=["is_active"])
            return redirect("polls_manage")

        elif action == "delete_poll":
            DashboardPoll.objects.filter(id=request.POST.get("poll_id")).delete()
            messages.info(request, "Опрос удалён.")
            return redirect("polls_manage")

        elif action == "pick_winner":
            poll = get_object_or_404(DashboardPoll, id=request.POST.get("poll_id"))
            voters = list(
                DashboardPollVote.objects.filter(poll=poll).select_related(
                    "user__student_profile__room", "option"
                )
            )
            if voters:
                chosen = random.choice(voters)
                room_num = (
                    chosen.user.student_profile.room.number
                    if hasattr(chosen.user, "student_profile")
                    and chosen.user.student_profile.room
                    else "—"
                )
                messages.success(
                    request,
                    f"Случайный счастливчик опроса «{poll.title}»: {chosen.user.full_name} (комн. {room_num})!",
                )
            else:
                messages.warning(request, "В этом опросе ещё никто не проголосовал.")
            return redirect("polls_manage")

    polls_data = []
    for poll in DashboardPoll.objects.prefetch_related("options").all():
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
        polls_data.append({"poll": poll, "options": opts, "total_votes": total})

    return render(
        request,
        "community/polls_manage.html",
        {"polls_data": polls_data, "lucky_winner": lucky_winner},
    )


COUNCIL_ROLE_CHOICES = [
    (User.Role.CHAIRMAN, "Председатель студсовета"),
    (User.Role.ELDER, "Староста"),
    (User.Role.SANITARY, "Сансектор"),
    (User.Role.CULTURAL, "Культорг"),
    (User.Role.SPORT, "Спорторг"),
    (User.Role.MEDIA, "Медийщик"),
    (User.Role.PROFORG, "Профорг"),
    (User.Role.SECRETARY, "Секретарь"),
]
COUNCIL_ROLE_CODES = {code for code, _ in COUNCIL_ROLE_CHOICES}


def _can_manage_council(user):
    return user.role in {"chairman", "commandant"} or user.is_superuser


def _assign_council_member(
    user,
    role_code,
    role_title="",
    sector=None,
    vk_url="",
    tg_url="",
    photo=None,
    order=10,
):
    """Назначает роль пользователю, привязывает участок старосте и синхронизирует карточку в Инфо."""
    if role_code not in COUNCIL_ROLE_CODES:
        return None

    # 1. Обновляем роль аккаунта
    user.role = role_code
    user.save(update_fields=["role"])

    # 2. Если назначен старостой на участок — привязываем к Sector
    if role_code == User.Role.ELDER and sector:
        sector.elder = user
        sector.save(update_fields=["elder"])

    # 3. Определяем подпись должности и комнату
    if not role_title:
        if role_code == User.Role.ELDER and sector:
            role_title = f"Староста ({sector.name})"
        else:
            role_title = dict(COUNCIL_ROLE_CHOICES).get(
                role_code, user.get_role_display()
            )

    profile = getattr(user, "student_profile", None)
    room_str = f"комн. {profile.room.number}" if (profile and profile.room) else ""

    # 4. Создаём или обновляем карточку CouncilMember
    card = CouncilMember.objects.filter(user=user).first()
    if not card:
        card = CouncilMember(user=user)

    card.full_name = user.full_name
    card.role_title = role_title
    if room_str:
        card.room_number = room_str
    if user.phone:
        card.phone = user.phone
    if vk_url:
        card.vk_url = vk_url
    if tg_url:
        card.tg_url = tg_url
    if photo:
        card.photo = photo
    if order is not None:
        card.order = order
    card.save()
    return card


def _collect_council_sheet_rows():
    """Собирает единый список действующего СС для Явочного листа заседания (без дублей)."""
    rows = []
    seen_user_ids = set()

    # Сначала карточки из CouncilMember (в заданном порядке)
    for card in CouncilMember.objects.select_related(
        "user__student_profile__room"
    ).all():
        if card.user_id:
            seen_user_ids.add(card.user_id)
        room = card.room_number
        if (
            not room
            and card.user
            and hasattr(card.user, "student_profile")
            and card.user.student_profile.room
        ):
            room = f"комн. {card.user.student_profile.room.number}"
        rows.append(
            {
                "full_name": card.user.full_name if card.user else card.full_name,
                "role_title": card.role_title,
                "room": room or "—",
            }
        )

    # Добавляем пользователей с ролями СС, у которых ещё нет карточки в Инфо
    extra_users = (
        User.objects.filter(role__in=COUNCIL_ROLE_CODES, is_active=True)
        .exclude(id__in=seen_user_ids)
        .select_related("student_profile__room")
        .order_by("role", "last_name")
    )
    for u in extra_users:
        room = (
            f"комн. {u.student_profile.room.number}"
            if hasattr(u, "student_profile") and u.student_profile.room
            else "—"
        )
        rows.append(
            {
                "full_name": u.full_name,
                "role_title": u.get_role_display(),
                "room": room,
            }
        )

    return rows


@login_required
def council_manage(request):
    """Веб-раздел управления составом студсовета (роли + карточки в Инфо)."""
    if not _can_manage_council(request.user):
        return HttpResponseForbidden(
            "Доступ только для председателя студсовета и коменданта."
        )

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "assign":
            user_id = request.POST.get("user_id")
            role_code = request.POST.get("role_code", "")
            role_title = request.POST.get("role_title", "").strip()
            sector_id = request.POST.get("sector_id") or None
            vk_url = request.POST.get("vk_url", "").strip()
            tg_url = request.POST.get("tg_url", "").strip()
            photo = request.FILES.get("photo")
            try:
                order = int(request.POST.get("order") or 10)
            except ValueError:
                order = 10

            target_user = User.objects.filter(id=user_id).first()
            sector = Sector.objects.filter(id=sector_id).first() if sector_id else None
            if target_user and role_code in COUNCIL_ROLE_CODES:
                _assign_council_member(
                    user=target_user,
                    role_code=role_code,
                    role_title=role_title,
                    sector=sector,
                    vk_url=vk_url,
                    tg_url=tg_url,
                    photo=photo,
                    order=order,
                )
                messages.success(
                    request,
                    f"{target_user.full_name} назначен(а) на должность ({target_user.get_role_display()}).",
                )
                log_audit(
                    request,
                    AuditLog.Category.ROLE,
                    "Назначение в студсовет",
                    f"{target_user.full_name} → {target_user.get_role_display()}",
                )
            return redirect("council_manage")

        elif action == "update_card":
            card = get_object_or_404(CouncilMember, id=request.POST.get("card_id"))
            card.role_title = (
                request.POST.get("role_title", card.role_title).strip()
                or card.role_title
            )
            card.room_number = request.POST.get("room_number", card.room_number).strip()
            card.phone = request.POST.get("phone", card.phone).strip()
            card.vk_url = request.POST.get("vk_url", "").strip()
            card.tg_url = request.POST.get("tg_url", "").strip()
            try:
                card.order = int(request.POST.get("order") or card.order)
            except ValueError:
                pass
            if request.FILES.get("photo"):
                card.photo = request.FILES["photo"]
            new_role = request.POST.get("role_code")
            if (
                card.user
                and new_role in COUNCIL_ROLE_CODES
                and card.user.role != new_role
            ):
                card.user.role = new_role
                card.user.save(update_fields=["role"])
            card.save()
            messages.success(request, f"Карточка «{card.full_name}» обновлена.")
            return redirect("council_manage")

        elif action == "remove_card":
            card = get_object_or_404(CouncilMember, id=request.POST.get("card_id"))
            name = card.full_name
            if card.user:
                Sector.objects.filter(elder=card.user).update(elder=None)
                card.user.role = User.Role.STUDENT
                card.user.save(update_fields=["role"])
            card.delete()
            messages.info(
                request, f"{name} снят(а) с должности, роль возвращена в «Студент»."
            )
            log_audit(
                request, AuditLog.Category.ROLE, "Снятие с должности СС", name
            )  # или u.full_name
            return redirect("council_manage")

        elif action == "demote_user":
            u = get_object_or_404(User, id=request.POST.get("user_id"))
            Sector.objects.filter(elder=u).update(elder=None)
            CouncilMember.objects.filter(user=u).delete()
            u.role = User.Role.STUDENT
            u.save(update_fields=["role"])
            messages.info(request, f"Полномочия пользователя {u.full_name} сняты.")
            log_audit(
                request, AuditLog.Category.ROLE, "Снятие с должности СС", name
            )  # или u.full_name
            return redirect("council_manage")

    cards = CouncilMember.objects.select_related("user__student_profile__room").all()
    linked_user_ids = {c.user_id for c in cards if c.user_id}

    # Пользователи с ролями СС, которые ещё не добавлены в карточки «Инфо»
    unlinked_council_users = (
        User.objects.filter(role__in=COUNCIL_ROLE_CODES, is_active=True)
        .exclude(id__in=linked_user_ids)
        .select_related("student_profile__room")
        .order_by("role", "last_name")
    )

    # Все активные пользователи для выбора при назначении
    candidates = (
        User.objects.filter(is_active=True)
        .exclude(role__in=[User.Role.COMMANDANT, User.Role.MANAGER])
        .select_related("student_profile__room")
        .order_by("last_name", "first_name")
    )

    return render(
        request,
        "community/council_manage.html",
        {
            "cards": cards,
            "unlinked_council_users": unlinked_council_users,
            "candidates": candidates,
            "role_choices": COUNCIL_ROLE_CHOICES,
            "sectors": Sector.objects.all(),
        },
    )


@login_required
def council_attendance_sheet(request):
    """Страница генерации и Ч/Б печати Явочного листа заседания Студсовета."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    meeting_date = request.GET.get("date") or date.today().isoformat()
    location = request.GET.get(
        "location", "Комната Студенческого Совета, ДАС № 2"
    ).strip()
    agenda = request.GET.get("agenda", "").strip()
    rows = _collect_council_sheet_rows()

    return render(
        request,
        "community/council_attendance_sheet.html",
        {
            "rows": rows,
            "meeting_date": meeting_date,
            "location": location,
            "agenda": agenda,
        },
    )


@login_required
def council_attendance_sheet_docx(request):
    """Выгрузка Явочного листа заседания Студсовета в .docx."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    from accounts.models import DormSettings

    meeting_date_raw = request.GET.get("date") or date.today().isoformat()
    try:
        meeting_date_fmt = date.fromisoformat(meeting_date_raw).strftime("%d.%m.%Y")
    except ValueError:
        meeting_date_fmt = meeting_date_raw
    location = request.GET.get(
        "location", "Комната Студенческого Совета, ДАС № 2"
    ).strip()
    agenda = request.GET.get("agenda", "").strip()

    dorm_settings = DormSettings.get_solo()
    dorm_name = dorm_settings.dorm_name if dorm_settings else "ДАС № 2"
    uni_name = dorm_settings.university_name if dorm_settings else "ФГБОУ ВО «КНИТУ»"

    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Cm(1.8)
        sec.bottom_margin = Cm(1.8)
        sec.left_margin = Cm(2.0)
        sec.right_margin = Cm(1.5)

    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(11)

    p_uni = doc.add_paragraph(uni_name)
    p_uni.alignment = WD_ALIGN_PARAGRAPH.CENTER

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_before = Pt(6)
    p_title.paragraph_format.space_after = Pt(8)
    r_title = p_title.add_run(
        f"ЯВОЧНЫЙ ЛИСТ\nзаседания Студенческого Совета {dorm_name}"
    )
    r_title.bold = True
    r_title.font.size = Pt(14)

    doc.add_paragraph(
        f"Дата проведения: {meeting_date_fmt} г.   |   Место проведения: {location}"
    )
    if agenda:
        p_ag = doc.add_paragraph()
        r_ag = p_ag.add_run("Повестка дня: ")
        r_ag.bold = True
        p_ag.add_run(agenda)

    rows = _collect_council_sheet_rows()
    table = doc.add_table(rows=1, cols=5)
    table.style = "Table Grid"
    headers = ["№", "ФИО", "Должность", "Комната", "Подпись"]
    col_widths = [Cm(1.1), Cm(6.0), Cm(5.0), Cm(2.2), Cm(3.2)]

    for i, text in enumerate(headers):
        cell = table.rows[0].cells[i]
        cell.width = col_widths[i]
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(text)
        run.bold = True

    for idx, row in enumerate(rows, start=1):
        cells = table.add_row().cells
        vals = [str(idx), row["full_name"], row["role_title"], row["room"], ""]
        for i, val in enumerate(vals):
            cells[i].width = col_widths[i]
            p = cells[i].paragraphs[0]
            if i in (0, 3):
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.add_run(val)

    p_sig = doc.add_paragraph()
    p_sig.paragraph_format.space_before = Pt(16)
    p_sig.add_run(
        "Председатель Студенческого Совета: ___________________ / _______________________"
    )

    buf = BytesIO()
    doc.save(buf)
    size = buf.tell()
    buf.seek(0)

    response = FileResponse(
        buf,
        as_attachment=True,
        filename=f"Yavochniy_list_SS_{meeting_date_raw}.docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Length"] = str(size)
    response["Cache-Control"] = "no-store"
    return response


@login_required
def media_edit(request, post_id):
    """Редактирование поста в Медиа без Админки."""
    if (
        request.user.role not in {"media", "chairman", "commandant"}
        and not request.user.is_superuser
    ):
        return HttpResponseForbidden(
            "Редактировать посты могут только медийщик, председатель и комендант."
        )

    post = get_object_or_404(NewsPost, id=post_id)
    if request.method == "POST":
        post.title = request.POST.get("title", post.title).strip() or post.title
        post.content = request.POST.get("content", post.content).strip()
        post.is_pinned = request.POST.get("is_pinned") == "on"
        if request.POST.get("remove_image") == "on" and post.image:
            post.image.delete(save=False)
            post.image = None
        if request.FILES.get("image"):
            post.image = request.FILES["image"]
        post.save()
        messages.success(request, "Пост обновлён.")
        return redirect("media_list")

    posts = NewsPost.objects.select_related("author").all()
    paginator = Paginator(posts, 10)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "community/media_edit.html",
        {"posts": page_obj.object_list, "page_obj": page_obj},
    )


@login_required
def event_edit(request, event_id):
    """Редактирование мероприятия без Админки."""
    if not _can_mark_attendance(request.user):
        return HttpResponseForbidden("Доступ только для студсовета и администрации.")

    event = get_object_or_404(Event, id=event_id)
    if request.method == "POST":
        event.title = request.POST.get("title", event.title).strip() or event.title
        cat = request.POST.get("category", event.category)
        if cat in dict(Event.Category.choices):
            event.category = cat
        if request.POST.get("date"):
            event.date = request.POST.get("date")
        if hasattr(event, "location"):
            event.location = request.POST.get("location", "").strip()
        event.description = request.POST.get("description", "").strip()
        try:
            event.points = max(0, int(request.POST.get("points") or event.points))
        except ValueError:
            pass
        event.save()
        messages.success(request, "Мероприятие обновлено.")
        return redirect("events_list")

    return render(
        request,
        "community/event_edit.html",
        {"event": event, "categories": Event.Category.choices},
    )


@login_required
def initiatives_hub(request):
    """Предложка инициатив ДАС (с лайками) + анонимные обращения к руководству."""
    can_manage = (
        request.user.role in {"chairman", "commandant"} or request.user.is_superuser
    )
    can_moderate = request.user.role != "student" or request.user.is_superuser

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "create_idea":
            title = request.POST.get("title", "").strip()
            description = request.POST.get("description", "").strip()
            is_anon = request.POST.get("is_anonymous_appeal") == "on"
            if title and description:
                Initiative.objects.create(
                    title=title,
                    description=description,
                    author=None if is_anon else request.user,
                    is_anonymous_appeal=is_anon,
                )
                if is_anon:
                    messages.success(
                        request,
                        "Анонимное обращение отправлено председателю и коменданту.",
                    )
                else:
                    messages.success(request, "Инициатива опубликована в Предложке!")
            return redirect("initiatives_hub")

        elif action == "toggle_vote":
            idea = get_object_or_404(
                Initiative, id=request.POST.get("idea_id"), is_anonymous_appeal=False
            )
            vote, created = InitiativeVote.objects.get_or_create(
                initiative=idea, user=request.user
            )
            if not created:
                vote.delete()
            return redirect("initiatives_hub")

        elif action == "update_status" and can_moderate:
            idea = get_object_or_404(Initiative, id=request.POST.get("idea_id"))
            if idea.is_anonymous_appeal and not can_manage:
                return HttpResponseForbidden(
                    "Анонимные обращения могут обрабатывать только председатель и комендант."
                )
            new_status = request.POST.get("status", idea.status)
            if new_status in dict(Initiative.Status.choices):
                idea.status = new_status
            idea.staff_reply = request.POST.get("staff_reply", "").strip()
            idea.save(update_fields=["status", "staff_reply"])
            messages.success(request, "Статус и ответ обновлены.")
            return redirect("initiatives_hub")

        elif action == "delete_idea" and can_manage:
            Initiative.objects.filter(id=request.POST.get("idea_id")).delete()
            messages.info(request, "Запись удалена.")
            return redirect("initiatives_hub")

    status_filter = request.GET.get("status", "all")
    ideas_qs = (
        Initiative.objects.filter(is_anonymous_appeal=False)
        .select_related("author")
        .annotate(votes_count=Count("votes"))
        .order_by("-votes_count", "-created_at")
    )
    if status_filter in dict(Initiative.Status.choices):
        ideas_qs = ideas_qs.filter(status=status_filter)

    user_voted_ids = set(
        InitiativeVote.objects.filter(user=request.user).values_list(
            "initiative_id", flat=True
        )
    )
    anon_tab = request.GET.get("anon", "active")
    anon_appeals = []
    anon_active_count = 0
    anon_archive_count = 0
    anon_active = []
    anon_archive = []
    if can_manage:
        base_anon = Initiative.objects.filter(is_anonymous_appeal=True).order_by(
            "-created_at"
        )
        active_statuses = [Initiative.Status.NEW, Initiative.Status.IN_PROGRESS]
        anon_active = list(base_anon.filter(status__in=active_statuses))
        anon_archive = list(base_anon.exclude(status__in=active_statuses))

    return render(
        request,
        "community/initiatives.html",
        {
            "ideas": ideas_qs,
            "user_voted_ids": user_voted_ids,
            "anon_appeals": anon_appeals,
            "anon_tab": anon_tab,
            "anon_active_count": anon_active_count,
            "anon_archive_count": anon_archive_count,
            "statuses": Initiative.Status.choices,
            "status_filter": status_filter,
            "can_manage": can_manage,
            "can_moderate": can_moderate,
            "anon_active": anon_active,
            "anon_archive": anon_archive,
        },
    )


@login_required
def board_list(request):
    """Бюро находок и Барахолка ДАС."""
    can_moderate = (
        request.user.role in {"chairman", "commandant", "media"}
        or request.user.is_superuser
    )

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "create":
            category = request.POST.get("category", BoardPost.Category.LOST)
            title = request.POST.get("title", "").strip()
            description = request.POST.get("description", "").strip()
            price = request.POST.get("price", "").strip()
            if title and description and category in dict(BoardPost.Category.choices):
                BoardPost.objects.create(
                    author=request.user,
                    category=category,
                    title=title,
                    description=description,
                    price=price if category == BoardPost.Category.SELL else "",
                    image=request.FILES.get("image"),
                )
                messages.success(request, "Объявление опубликовано!")
            return redirect("board_list")

        elif action == "toggle_closed":
            post = get_object_or_404(BoardPost, id=request.POST.get("post_id"))
            if post.author_id == request.user.id or can_moderate:
                post.is_closed = not post.is_closed
                post.save(update_fields=["is_closed"])
            return redirect("board_list")

        elif action == "delete":
            post = get_object_or_404(BoardPost, id=request.POST.get("post_id"))
            if post.author_id == request.user.id or can_moderate:
                post.delete()
                messages.info(request, "Объявление удалено.")
            return redirect("board_list")

    cat = request.GET.get("category", "all")
    q = request.GET.get("q", "").strip()

    posts_qs = BoardPost.objects.select_related("author__student_profile__room").all()
    if cat in dict(BoardPost.Category.choices):
        posts_qs = posts_qs.filter(category=cat)

    if q:
        q_low = q.lower()
        posts = [
            p
            for p in posts_qs
            if q_low in f"{p.title} {p.description} {p.author.full_name}".lower()
        ]
    else:
        posts = list(posts_qs)

    from django.core.paginator import Paginator

    paginator = Paginator(posts, 12)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "community/board.html",
        {
            "posts": page_obj.object_list,
            "page_obj": page_obj,
            "categories": BoardPost.Category.choices,
            "selected_category": cat,
            "q": q,
            "can_moderate": can_moderate,
        },
    )


PWA_ICON_192 = "/static/img/pwa/icon-192.png"
PWA_ICON_512 = "/static/img/pwa/icon-512.png"
PWA_ICON_MASKABLE = "/static/img/pwa/icon-maskable-512.png"
PWA_APPLE_TOUCH_ICON = "/static/img/pwa/apple-touch-icon-180.png"


def pwa_manifest(request):
    """Динамический PWA manifest.json с брендингом из DormSettings."""
    from accounts.models import DormSettings

    cfg = DormSettings.get_solo()
    dorm_name = cfg.dorm_name if cfg else "ДАС № 2"
    primary = cfg.primary_color if cfg else "#dc3545"
    navbar = cfg.navbar_color if cfg else "#212529"

    shortcut_icons = [
        {"src": PWA_ICON_192, "sizes": "192x192", "type": "image/png"}
    ]

    data = {
        "id": "/",
        "name": f"{dorm_name} — Система общежития",
        "short_name": dorm_name,
        "description": f"Личный кабинет и сервисы общежития {dorm_name}",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "display_override": ["standalone", "minimal-ui"],
        "orientation": "portrait-primary",
        "background_color": navbar,
        "theme_color": primary,
        "lang": "ru",
        "dir": "ltr",
        "categories": ["education", "utilities"],
        "prefer_related_applications": False,
        "icons": [
            {
                "src": PWA_ICON_192,
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": PWA_ICON_512,
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any",
            },
            {
                "src": PWA_ICON_MASKABLE,
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ],
        "shortcuts": [
            {
                "name": "Мой пропуск",
                "short_name": "Пропуск",
                "description": "Электронный пропуск для вахты",
                "url": reverse("my_digital_pass"),
                "icons": shortcut_icons,
            },
            {
                "name": "Сообщения",
                "short_name": "Чат",
                "description": "Личные сообщения и чаты общежития",
                "url": reverse("messages_hub"),
                "icons": shortcut_icons,
            },
            {
                "name": "Прачечная",
                "short_name": "Прачечная",
                "description": "Свободные стиральные машины",
                "url": reverse("laundry_view"),
                "icons": shortcut_icons,
            },
        ],
    }
    response = JsonResponse(
        data, content_type="application/manifest+json; charset=utf-8"
    )
    response["Cache-Control"] = "no-cache"
    return response


def pwa_service_worker(request):
    """Service Worker: оффлайн-доступ к пропуску, кэш статики и оффлайн-страница."""
    js_code = r"""
const SW_VERSION = 'v18';
const STATIC_CACHE = 'das-static-' + SW_VERSION;
const RUNTIME_CACHE = 'das-runtime-' + SW_VERSION;
const OFFLINE_URL = '/static/offline.html';

// Оболочка, которая нужна для оффлайн-пропуска (QR рисуется локальным qrcode.min.js)
// URL должны совпадать с версионированными ссылками в base.html,
// иначе после обновления CSS/JS пользователь получит старую версию из кэша.
const PRECACHE_URLS = [
    OFFLINE_URL,
    '/static/css/themes.css?v=3',
    '/static/css/mobile.css?v=4',
    '/static/css/skeleton.css?v=3',
    '/static/css/design-system.css?v=10',
    '/static/js/qrcode.min.js',
    '/static/img/pwa/icon-192.png',
    '/static/img/pwa/icon-512.png',
    '/static/img/pwa/apple-touch-icon-180.png'
];

// Внешние CDN: кэшируем после первой загрузки (Bootstrap, иконки, шрифты)
const CDN_HOSTS = [
    'cdn.jsdelivr.net',
    'fonts.googleapis.com',
    'fonts.gstatic.com',
    'cdnjs.cloudflare.com'
];

// Страницы, которые нельзя класть в кэш (авторизация, админка)
const NO_CACHE_PREFIXES = [
    '/admin/',
    '/login',
    '/logout',
    '/register',
    '/password',
    '/set-password',
    '/reset'
];

self.addEventListener('install', (event) => {
    event.waitUntil(
        caches.open(STATIC_CACHE)
            .then((cache) => cache.addAll(PRECACHE_URLS))
            .then(() => self.skipWaiting())
    );
});

self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys()
            .then((keys) => Promise.all(
                keys
                    .filter((key) => key !== STATIC_CACHE && key !== RUNTIME_CACHE)
                    .map((key) => caches.delete(key))
            ))
            .then(() => self.clients.claim())
    );
});

function isNoCachePath(pathname) {
    return NO_CACHE_PREFIXES.some((prefix) => pathname.startsWith(prefix));
}

// Прогрев кэша для страницы пропуска (HTML + фото + скрипт QR)
self.addEventListener('message', (event) => {
    const data = event.data || {};
    if (data.type !== 'CACHE_URLS' || !Array.isArray(data.urls)) return;
    const urls = data.urls.filter((u) => typeof u === 'string' && u.startsWith('/'));
    event.waitUntil(
        caches.open(RUNTIME_CACHE).then((cache) =>
            Promise.all(urls.map((url) =>
                fetch(url, { credentials: 'same-origin' })
                    .then((resp) => {
                        if (resp && resp.status === 200) return cache.put(url, resp);
                    })
                    .catch(() => {})
            ))
        )
    );
});

self.addEventListener('fetch', (event) => {
    const request = event.request;
    if (request.method !== 'GET') return;
    if (request.headers.has('range')) return;

    const url = new URL(request.url);

    // Навигация: network-first, при оффлайне — из кэша или оффлайн-страница
    if (request.mode === 'navigate') {
        event.respondWith(
            fetch(request)
                .then((response) => {
                    const cacheable = response
                        && response.status === 200
                        && response.type === 'basic'
                        && !isNoCachePath(url.pathname);
                    if (cacheable) {
                        const copy = response.clone();
                        event.waitUntil(
                            caches.open(RUNTIME_CACHE).then((cache) => {
                                // Редирект (например, /my-pass/ -> /students/1/pass/)
                                // сохраняем под итоговым URL, чтобы его можно было открыть оффлайн
                                const key = response.redirected
                                    ? new Request(response.url)
                                    : request;
                                return cache.put(key, copy);
                            }).catch(() => {})
                        );
                    }
                    return response;
                })
                .catch(() =>
                    caches.match(request, { ignoreSearch: true })
                        .then((cached) => cached || caches.match(OFFLINE_URL))
                )
        );
        return;
    }

    // Внешние CDN: cache-first
    if (CDN_HOSTS.includes(url.hostname)) {
        event.respondWith(
            caches.open(RUNTIME_CACHE).then((cache) =>
                cache.match(request).then((cached) => {
                    if (cached) return cached;
                    return fetch(request)
                        .then((response) => {
                            if (response && (response.ok || response.type === 'opaque')) {
                                cache.put(request, response.clone()).catch(() => {});
                            }
                            return response;
                        })
                        .catch(() => new Response('', { status: 504, statusText: 'Offline' }));
                })
            )
        );
        return;
    }

    // Только свой origin для остальных запросов
    if (url.origin !== self.location.origin) return;
    if (isNoCachePath(url.pathname)) return;

    // Статика и прочие GET: stale-while-revalidate.
    // Для CSS/JS учитываем query-строку версии (?v=...), чтобы после
    // обновления не отдавать старую версию файла из кэша.
    event.respondWith(
        caches.open(RUNTIME_CACHE).then((cache) =>
            cache.match(request).then((cached) => {
                const network = fetch(request)
                    .then((response) => {
                        if (response && response.status === 200 && response.type === 'basic') {
                            cache.put(request, response.clone()).catch(() => {});
                        }
                        return response;
                    })
                    .catch(() => cached || new Response('', { status: 504, statusText: 'Offline' }));
                if (cached) {
                    event.waitUntil(network.catch(() => {}));
                    return cached;
                }
                return network;
            })
        )
    );
});
""".strip()
    response = HttpResponse(
        js_code, content_type="application/javascript; charset=utf-8"
    )
    # Чтобы браузер быстрее подхватывал обновления Service Worker
    response["Cache-Control"] = "no-cache"
    response["Service-Worker-Allowed"] = "/"
    return response


@csrf_exempt
def vk_callback(request):
    """Webhook-эндпоинт для VK Callback API (работает 24/7 на PythonAnywhere)."""
    if request.method != "POST":
        return HttpResponse("Method Not Allowed", status=405)

    try:
        data = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return HttpResponse("Bad Request", status=400)

    expected_secret = getattr(settings, "VK_CALLBACK_SECRET", "")
    if expected_secret and data.get("secret") != expected_secret:
        return HttpResponse("Forbidden", status=403)

    event_type = data.get("type")

    if event_type == "confirmation":
        return HttpResponse(getattr(settings, "VK_CALLBACK_CONFIRMATION", ""))

    if event_type == "message_new":
        if is_duplicate_event(data.get("event_id")):
            return HttpResponse("ok")

        obj = data.get("object") or {}
        msg = obj.get("message") or obj
        vk_uid = msg.get("from_id")
        peer_id = msg.get("peer_id", vk_uid)
        text = msg.get("text", "")

        # Отвечаем только на личные сообщения пользователей (игнорируем беседы и ботов)
        if vk_uid and vk_uid > 0 and peer_id == vk_uid:
            try:
                handle_vk_message(vk_uid, peer_id, text)
            except Exception:
                logging.getLogger(__name__).exception("VK callback handling error")

    return HttpResponse("ok")