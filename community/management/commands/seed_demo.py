import random
from datetime import date, time, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import (
    AuditLog,
    GuestVisit,
    Room,
    RoomTransferRequest,
    Sector,
    StudentProfile,
    User,
)
from community.models import (
    BoardPost,
    Budget,
    BudgetItem,
    DashboardPoll,
    DashboardPollOption,
    DashboardPollVote,
    Event,
    EventAttendance,
    Initiative,
    InitiativeVote,
    NewsPost,
    WorkPlan,
    WorkPlanItem,
)
from maintenance.models import LinenRecord, RepairRequest
from schedules.models import SanitaryCheck


class Command(BaseCommand):
    help = "Наполняет систему реалистичными демо-данными для показа научруку и защиты диплома (без удаления существующей базы)."

    def handle(self, *args, **options):
        random.seed(42)
        today = date.today()

        # Находим администратора / председателя для авторства записей
        staff_user = (
            User.objects.filter(
                role__in=[User.Role.CHAIRMAN, User.Role.COMMANDANT]
            ).first()
            or User.objects.filter(is_superuser=True).first()
            or User.objects.first()
        )
        if not staff_user:
            self.stderr.write(
                self.style.ERROR(
                    "В базе нет ни одного пользователя. Сначала создайте суперпользователя."
                )
            )
            return

        # Убеждаемся, что есть хотя бы базовые участки и комнаты (если база пустая)
        rooms = list(Room.objects.all())
        if not rooms:
            sec, _ = Sector.objects.get_or_create(name="2 этаж (ЛК)")
            for num in ("201", "202", "203", "204", "301", "302"):
                r, _ = Room.objects.get_or_create(
                    number=num,
                    defaults={"floor": int(num[0]), "sector": sec, "capacity": 3},
                )
                rooms.append(r)

        active_students = list(
            StudentProfile.objects.select_related("user", "room").filter(
                is_evicted=False,
                approval_status=StudentProfile.ApprovalStatus.APPROVED,
                user__is_active=True,
            )[:60]
        )

        # ------------------------------------------------------------------
        # 1. Заявки на заселение (в статусе «На проверке» для умного подбора)
        # ------------------------------------------------------------------
        pending_specs = [
            (
                "demo_reg_1",
                "Галимов",
                "Тимур",
                "Рамилевич",
                "ИУАИТ",
                "4121-21",
                1,
                "+7 917 111-22-01",
            ),
            (
                "demo_reg_2",
                "Соколова",
                "Дарья",
                "Алексеевна",
                "ИХНМ",
                "1121-31",
                1,
                "+7 917 111-22-02",
            ),
            (
                "demo_reg_3",
                "Хакимов",
                "Азат",
                "Ильдарович",
                "ИУАИТ",
                "4121-22",
                2,
                "+7 917 111-22-03",
            ),
            (
                "demo_reg_4",
                "Морозова",
                "Полина",
                "Дмитриевна",
                "ИП",
                "2121-11",
                1,
                "+7 917 111-22-04",
            ),
        ]
        pending_created = 0
        for uname, ln, fn, pat, inst, grp, crs, phone in pending_specs:
            u, created = User.objects.get_or_create(
                username=uname,
                defaults={
                    "last_name": ln,
                    "first_name": fn,
                    "patronymic": pat,
                    "phone": phone,
                    "email": f"{uname}@kstu.local",
                    "role": User.Role.STUDENT,
                    "is_active": False,
                },
            )
            if created:
                u.set_password("12345")
                u.save()
                StudentProfile.objects.create(
                    user=u,
                    institute=inst,
                    group_number=grp,
                    course=crs,
                    passport_number="9219 456123",
                    home_address="Республика Татарстан, г. Набережные Челны",
                    check_in_date=today,
                    med_086_date=today - timedelta(days=20),
                    fluorography_date=today - timedelta(days=15),
                    has_dermatologist=True,
                    approval_status=StudentProfile.ApprovalStatus.PENDING,
                )
                pending_created += 1

        # ------------------------------------------------------------------
        # 2. Обходные листы выселения (3 активных) + Архив выселившихся (3)
        # ------------------------------------------------------------------
        evict_proc_specs = [
            (
                "demo_evict_p1",
                "Николаев",
                "Артём",
                "Сергеевич",
                True,
                True,
                "Окончание обучения",
            ),
            (
                "demo_evict_p2",
                "Закирова",
                "Алина",
                "Маратовна",
                True,
                False,
                "Переезд на съёмную квартиру",
            ),
            (
                "demo_evict_p3",
                "Волков",
                "Даниил",
                "Олегович",
                False,
                False,
                "Академический отпуск",
            ),
        ]
        for idx, (uname, ln, fn, pat, linen_ok, room_ok, reason) in enumerate(
            evict_proc_specs
        ):
            u, created = User.objects.get_or_create(
                username=uname,
                defaults={
                    "last_name": ln,
                    "first_name": fn,
                    "patronymic": pat,
                    "role": User.Role.STUDENT,
                    "is_active": True,
                },
            )
            if created:
                u.set_password("12345")
                u.save()
                StudentProfile.objects.create(
                    user=u,
                    room=rooms[idx % len(rooms)],
                    group_number="4119-41",
                    course=4,
                    eviction_in_progress=True,
                    linen_returned=linen_ok,
                    room_inspected=room_ok,
                    room_inspected_by=staff_user if room_ok else None,
                    eviction_reason=reason,
                    approval_status=StudentProfile.ApprovalStatus.APPROVED,
                )

        evict_arch_specs = [
            (
                "demo_evict_a1",
                "Фёдоров",
                "Максим",
                "Игоревич",
                "214",
                35,
                "Выпуск 2026",
            ),
            (
                "demo_evict_a2",
                "Сафина",
                "Диана",
                "Рустамовна",
                "318",
                20,
                "По собственному желанию",
            ),
            (
                "demo_evict_a3",
                "Кузнецов",
                "Егор",
                "Павлович",
                "407",
                10,
                "Перевод в другой ДАС",
            ),
        ]
        for uname, ln, fn, pat, old_room, days_ago, reason in evict_arch_specs:
            u, created = User.objects.get_or_create(
                username=uname,
                defaults={
                    "last_name": ln,
                    "first_name": fn,
                    "patronymic": pat,
                    "role": User.Role.STUDENT,
                    "is_active": False,
                },
            )
            if created:
                u.set_password("12345")
                u.save()
                StudentProfile.objects.create(
                    user=u,
                    room=None,
                    evicted_from_room=old_room,
                    group_number="4118-41",
                    course=4,
                    is_evicted=True,
                    eviction_in_progress=False,
                    linen_returned=True,
                    room_inspected=True,
                    room_inspected_by=staff_user,
                    eviction_date=today - timedelta(days=days_ago),
                    eviction_reason=reason,
                    approval_status=StudentProfile.ApprovalStatus.APPROVED,
                )

        # ------------------------------------------------------------------
        # 3. Мероприятия за последние 6 месяцев + явка (для графиков и аттестации)
        # ------------------------------------------------------------------
        events_specs = [
            (
                "Осенний субботник ДАС-2",
                Event.Category.SANITARY,
                -145,
                8,
                "Двор ДАС № 2",
            ),
            (
                "Посвящение в жильцы ДАС-2",
                Event.Category.CULTURAL,
                -118,
                10,
                "Красный Уголок (225)",
            ),
            (
                "Турнир по настольному теннису",
                Event.Category.SPORT,
                -90,
                8,
                "Спортзал (подвал ПК)",
            ),
            (
                "Интеллектуальный квиз «Что? Где? ДАС?»",
                Event.Category.CULTURAL,
                -62,
                7,
                "Красный Уголок (225)",
            ),
            (
                "Межэтажный турнир по волейболу",
                Event.Category.SPORT,
                -36,
                8,
                "Спортплощадка",
            ),
            (
                "Киновечер и вечер настольных игр",
                Event.Category.CULTURAL,
                -14,
                5,
                "Красный Уголок (225)",
            ),
            (
                "Генеральный санитарный день",
                Event.Category.SANITARY,
                -5,
                6,
                "Все этажи",
            ),
            (
                "Новогодний огонёк ДАС-2",
                Event.Category.CULTURAL,
                7,
                10,
                "Красный Уголок (225)",
            ),
            (
                "Собрание актива и старост этажей",
                Event.Category.GENERAL,
                12,
                5,
                "Комната СС",
            ),
        ]
        created_events = []
        for title, cat, delta_days, pts, loc in events_specs:
            ev_date = today + timedelta(days=delta_days)
            ev, created = Event.objects.get_or_create(
                title=title,
                defaults={
                    "category": cat,
                    "date": ev_date,
                    "points": pts,
                    "description": f"Плановое мероприятие общежития: {title}. Ждём всех желающих!",
                    "created_by": staff_user,
                },
            )
            if created and hasattr(ev, "location"):
                ev.location = loc
                ev.save(update_fields=["location"])
            created_events.append((ev, delta_days))

            # Для прошедших мероприятий заполняем явку случайными студентами
            if delta_days < 0 and active_students and ev.attendances.count() < 10:
                sample_size = min(len(active_students), random.randint(14, 34))
                for sp in random.sample(active_students, sample_size):
                    EventAttendance.objects.get_or_create(
                        event=ev,
                        student=sp,
                        defaults={"points_awarded": pts, "marked_by": staff_user},
                    )

        # ------------------------------------------------------------------
        # 4. Посты в «Медиа»
        # ------------------------------------------------------------------
        posts_specs = [
            (
                "Открыта запись на Новогодний огонёк ДАС-2!",
                (
                    "Друзья, совсем скоро главный зимний вечер нашего общежития!\n\n"
                    "Вас ждут конкурсы, живая музыка, розыгрыш фирменной раздатки среди всех пришедших по QR-отметке и сладкий стол. "
                    "Приходите в Красный уголок (комн. 225) в 19:00!"
                ),
                True,
            ),
            (
                "Итоги квиза «Что? Где? ДАС?»",
                (
                    "В квизе приняли участие 7 команд со всех этажей. Первое место заняла сборная 4 этажа (правое крыло)! "
                    "Все участники получили баллы в аттестацию и памятные сувениры от Профкома."
                ),
                False,
            ),
            (
                "Напоминание о продлении флюорографии",
                (
                    "Просим студентов, у которых в личном профиле появилась отметка о скором истечении флюорографии, "
                    "заранее пройти обследование и занести справку коменданту (Пн–Пт, 8:00–17:00)."
                ),
                False,
            ),
        ]
        for title, content, pinned in posts_specs:
            NewsPost.objects.get_or_create(
                title=title,
                defaults={
                    "content": content,
                    "author": staff_user,
                    "is_pinned": pinned,
                },
            )

        # ------------------------------------------------------------------
        # 5. Заявки на ремонт (все 4 категории и статуса для Chart.js)
        # ------------------------------------------------------------------
        repairs_specs = [
            (
                RepairRequest.Category.PLUMBING,
                "Подтекает смеситель в раковине, нужна замена прокладки.",
                RepairRequest.Status.NEW,
            ),
            (
                RepairRequest.Category.ELECTRICITY,
                "Мигает верхний светильник, перегорела лампа.",
                RepairRequest.Status.IN_PROGRESS,
            ),
            (
                RepairRequest.Category.FURNITURE,
                "Расшаталась ножка у письменного стола.",
                RepairRequest.Status.DONE,
            ),
            (
                RepairRequest.Category.PLUMBING,
                "Слабый напор горячей воды в душевой 1 этажа.",
                RepairRequest.Status.IN_PROGRESS,
            ),
            (
                RepairRequest.Category.FURNITURE,
                "Сломался замок на дверце шкафа.",
                RepairRequest.Status.NEW,
            ),
            (
                RepairRequest.Category.ELECTRICITY,
                "Не работает розетка у окна.",
                RepairRequest.Status.DONE,
            ),
            (
                RepairRequest.Category.OTHER,
                "Плохо закрывается форточка, сквозит.",
                RepairRequest.Status.DONE,
            ),
            (
                RepairRequest.Category.OTHER,
                "Просьба выдать дополнительный стул.",
                RepairRequest.Status.REJECTED,
            ),
        ]
        for idx, (cat, desc, st) in enumerate(repairs_specs):
            author_u = (
                active_students[idx % len(active_students)].user
                if active_students
                else staff_user
            )
            room_obj = (
                active_students[idx % len(active_students)].room
                if (
                    active_students and active_students[idx % len(active_students)].room
                )
                else rooms[idx % len(rooms)]
            )
            RepairRequest.objects.get_or_create(
                description=desc,
                defaults={
                    "author": author_u,
                    "room": room_obj,
                    "category": cat,
                    "status": st,
                },
            )

        # ------------------------------------------------------------------
        # 6. Журнал белья и сан. обходы
        # ------------------------------------------------------------------
        if active_students and LinenRecord.objects.count() < 6:
            for idx, sp in enumerate(active_students[:8]):
                returned = idx % 2 == 0
                LinenRecord.objects.create(
                    student=sp,
                    sets_count=1,
                    is_returned=returned,
                    returned_date=(today - timedelta(days=idx + 2))
                    if returned
                    else None,
                    issued_by=staff_user,
                )

        if SanitaryCheck.objects.count() < 15:
            check_date = today - timedelta(days=3)
            for r in rooms[:20]:
                SanitaryCheck.objects.get_or_create(
                    room=r,
                    date=check_date,
                    defaults={
                        "score": random.choice([3, 4, 4, 5, 5, 5]),
                        "comment": random.choice(
                            ["", "", "Всё отлично", "Вынести мусор", "Протереть стол"]
                        ),
                        "checked_by": staff_user,
                    },
                )

        # ------------------------------------------------------------------
        # 7. Сметы профорга + План работы СС
        # ------------------------------------------------------------------
        b1, b1_new = Budget.objects.get_or_create(
            title="Смета на Новогодний огонёк ДАС-2",
            defaults={
                "event": created_events[-2][0] if created_events else None,
                "status": Budget.Status.APPROVED,
                "notes": "Закупка призов, декора и угощений для студентов",
                "created_by": staff_user,
            },
        )
        if b1_new:
            for name, qty, unit, price in [
                ("Фирменные кружки ДАС-2", 15, "шт.", Decimal("320.00")),
                ("Стикерпаки с талисманом", 50, "шт.", Decimal("65.00")),
                ("Гирлянды и мишура", 6, "компл.", Decimal("450.00")),
                ("Чай, сладости и одноразовая посуда", 1, "набор", Decimal("2800.00")),
            ]:
                BudgetItem.objects.create(
                    budget=b1,
                    title=name,
                    quantity=qty,
                    unit=unit,
                    unit_price=price,
                    estimated_cost=price * qty,
                    status=BudgetItem.Status.APPROVED,
                    created_by=staff_user,
                )

        wp, wp_new = WorkPlan.objects.get_or_create(
            academic_year="2026-2027",
            defaults={"created_by": staff_user},
        )
        if wp_new or wp.items.count() == 0:
            wp_items = [
                (
                    WorkPlanItem.Section.ORG,
                    "Отчётно-выборная конференция (ОВК) ДАС № 2",
                    "Октябрь",
                    "Красный Уголок, ДАС №2",
                    "Председатель СС, секретарь",
                ),
                (
                    WorkPlanItem.Section.SOCIAL,
                    "Адаптационная встреча с первокурсниками",
                    "Сентябрь",
                    "Красный Уголок, ДАС №2",
                    "Старосты этажей, профорг",
                ),
                (
                    WorkPlanItem.Section.PREVENTIVE,
                    "Ежемесячные санитарные обходы комнат",
                    "В течение года",
                    "Этажи 1–4, ДАС №2",
                    "Сансектор, старосты",
                ),
                (
                    WorkPlanItem.Section.PATRIOTIC,
                    "Акция ко Дню Победы и возложение цветов",
                    "Май",
                    "Территория КНИТУ",
                    "Культорг, актив СС",
                ),
                (
                    WorkPlanItem.Section.CULTURAL,
                    "Новогодний огонёк и киновечера",
                    "Декабрь",
                    "Красный Уголок, ДАС №2",
                    "Культорг, медийщик",
                ),
                (
                    WorkPlanItem.Section.SPORT,
                    "Турнир ДАС-2 по настольному теннису и волейболу",
                    "Ноябрь – Апрель",
                    "Спортзал ДАС №2",
                    "Спорторг",
                ),
            ]
            for order_i, (sec, t, tf, loc, resp) in enumerate(wp_items, start=1):
                WorkPlanItem.objects.create(
                    plan=wp,
                    section=sec,
                    title=t,
                    timeframe=tf,
                    location=loc,
                    responsible=resp,
                    order=order_i,
                    created_by=staff_user,
                )

        # ------------------------------------------------------------------
        # 8. Опрос на Главной + Переселение + Журнал гостей (на сегодня!)
        # ------------------------------------------------------------------
        poll, poll_new = DashboardPoll.objects.get_or_create(
            title="Какой фильм смотрим в пятницу в Красном уголке?",
            defaults={
                "description": "Среди проголосовавших разыграем стикерпак ДАС-2!",
                "is_active": True,
                "created_by": staff_user,
            },
        )
        if poll_new:
            opts = [
                DashboardPollOption.objects.create(poll=poll, text=txt)
                for txt in ("Интерстеллар", "Начало", "Один дома", "Шрек 2")
            ]
            for sp in active_students[:18]:
                DashboardPollVote.objects.get_or_create(
                    poll=poll, user=sp.user, defaults={"option": random.choice(opts)}
                )

        if active_students and RoomTransferRequest.objects.count() < 2:
            RoomTransferRequest.objects.create(
                student=active_students[0],
                from_room=active_students[0].room,
                desired_room=rooms[-1],
                reason="Хочу переселиться в комнату к одногруппнику для совместной подготовки к сессии.",
                status=RoomTransferRequest.Status.PENDING,
            )
            if len(active_students) > 1:
                RoomTransferRequest.objects.create(
                    student=active_students[1],
                    from_room=active_students[1].room,
                    desired_room=rooms[0],
                    assigned_room=rooms[0],
                    reason="Просьба перевести на этаж ниже по состоянию здоровья.",
                    status=RoomTransferRequest.Status.APPROVED,
                    decision_comment="Согласовано комендантом",
                    reviewed_by=staff_user,
                    reviewed_at=timezone.now() - timedelta(days=4),
                )

        if active_students and GuestVisit.objects.filter(visit_date=today).count() == 0:
            GuestVisit.objects.create(
                host=active_students[0],
                guest_name="Каримов Булат Ильнарович",
                guest_doc="Студбилет КНИТУ № 44120",
                visit_date=today,
                time_from=time(16, 0),
                time_to=time(21, 0),
                purpose="Подготовка курсового проекта",
                status=GuestVisit.Status.APPROVED,
                approved_by=staff_user,
            )
            if len(active_students) > 1:
                GuestVisit.objects.create(
                    host=active_students[1],
                    guest_name="Иванова Мария Петровна",
                    guest_doc="Паспорт 9218 112233",
                    visit_date=today,
                    time_from=time(17, 30),
                    time_to=time(21, 30),
                    purpose="Визит родственников",
                    status=GuestVisit.Status.APPROVED,
                    approved_by=staff_user,
                )
            if len(active_students) > 2:
                GuestVisit.objects.create(
                    host=active_students[2],
                    guest_name="Орлов Кирилл Андреевич",
                    guest_doc="Студбилет № 55210",
                    visit_date=today + timedelta(days=1),
                    time_from=time(15, 0),
                    time_to=time(20, 0),
                    purpose="Репетиция номера на концерт",
                    status=GuestVisit.Status.PENDING,
                )

        # ------------------------------------------------------------------
        # 9. Предложка инициатив + Анонимное обращение + Барахолка + Аудит
        # ------------------------------------------------------------------
        ideas_specs = [
            (
                "Поставить кулер с водой в Красный уголок",
                "Во время квизов и киновечеров очень не хватает питьевой воды.",
                Initiative.Status.IN_PROGRESS,
                "Включили в заявку профорга на следующий месяц.",
                False,
            ),
            (
                "Добавить ещё 2 гантели в спортзал",
                "В вечернее время на гантели 12–16 кг очередь.",
                Initiative.Status.DONE,
                "Инвентарь закуплен и уже находится в спортзале!",
                False,
            ),
            (
                "Провести турнир по FIFA / настолкам на выходных",
                "Много желающих с 2 и 3 этажей.",
                Initiative.Status.NEW,
                "",
                False,
            ),
            (
                "Шумная компания на 3 этаже после 23:00",
                "Просим старосту 3 этажа провести беседу с комнатой в конце коридора — регулярно включают колонку ночью.",
                Initiative.Status.NEW,
                "",
                True,
            ),
        ]
        for idx, (t, desc, st, reply, is_anon) in enumerate(ideas_specs):
            idea, created = Initiative.objects.get_or_create(
                title=t,
                defaults={
                    "description": desc,
                    "author": None
                    if is_anon
                    else (
                        active_students[idx % len(active_students)].user
                        if active_students
                        else staff_user
                    ),
                    "is_anonymous_appeal": is_anon,
                    "status": st,
                    "staff_reply": reply,
                },
            )
            if created and not is_anon:
                for sp in random.sample(
                    active_students, min(len(active_students), random.randint(4, 14))
                ):
                    InitiativeVote.objects.get_or_create(initiative=idea, user=sp.user)

        board_specs = [
            (
                BoardPost.Category.FOUND,
                "Найдена связка ключей с синим брелоком",
                "Лежали на подоконнике у входа на 2 этаж. Забрать можно у меня в комнате.",
                "",
            ),
            (
                BoardPost.Category.LOST,
                "Потерян пропуск КНИТУ в районе прачечной",
                "Если кто-то нашёл пропуск — напишите, пожалуйста, в ЛС!",
                "",
            ),
            (
                BoardPost.Category.GIVEAWAY,
                "Отдам конспекты по матанализу и линейке (1–2 курс)",
                "Аккуратные тетради + шпаргалки к экзаменам, мне уже не нужны.",
                "",
            ),
            (
                BoardPost.Category.SELL,
                "Продам настольную LED-лампу с регулировкой яркости",
                "Состояние отличное, использовалась 1 семестр.",
                "850 ₽",
            ),
        ]
        for idx, (cat, t, desc, price) in enumerate(board_specs):
            BoardPost.objects.get_or_create(
                title=t,
                defaults={
                    "author": active_students[idx % len(active_students)].user
                    if active_students
                    else staff_user,
                    "category": cat,
                    "description": desc,
                    "price": price,
                },
            )

        if AuditLog.objects.count() < 3:
            AuditLog.objects.create(
                actor=staff_user,
                category=AuditLog.Category.SYSTEM,
                action="Инициализация демонстрационного стенда (seed_demo)",
                details="Наполнены демо-данные: заселение, выселение, мероприятия, сметы, гости и предложка.",
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Готово! Демо-данные загружены (новых заявок на заселение: {pending_created}, "
                f"мероприятий: {len(created_events)}, активных студентов: {len(active_students)})."
            )
        )
