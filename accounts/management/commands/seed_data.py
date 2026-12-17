import random
from datetime import date, timedelta

from django.core.management.base import BaseCommand

from accounts.models import Room, Sector, StudentProfile, User, ViolationAct
from community.models import BudgetItem, Event, EventAttendance, InfoArticle, NewsPost
from maintenance.models import LinenRecord, RepairRequest
from schedules.models import DutyEntry
from schedules.services import generate_monthly_schedule


class Command(BaseCommand):
    help = "Наполняет базу реалистичными тестовыми данными для демонстрации диплома"

    def handle(self, *args, **options):
        self.stdout.write("Запуск генерации тестовых данных...")

        # 1. Создаем ключевые роли для демонстрации RBAC (пароль у всех: 12345)
        staff_specs = [
            ("komendant", "Егорова", "Резеда", "Ринатовна", User.Role.COMMANDANT),
            ("predsedatel", "Смирнов", "Артем", "Олегович", User.Role.CHAIRMAN),
            ("starosta4", "Шилов", "Александр", "Сергеевич", User.Role.ELDER),
            ("starosta2", "Кузяев", "Евгений", "Игоревич", User.Role.ELDER),
            ("kultorg", "Волкова", "Алина", "Дмитриевна", User.Role.CULTURAL),
            ("proforg", "Морозов", "Денис", "Андреевич", User.Role.PROFORG),
            ("zavhoz", "Петрова", "Ольга", "Викторовна", User.Role.MANAGER),
            ("media", "Соколова", "Диана", "Маратовна", User.Role.MEDIA),
        ]

        users_by_login = {}
        for username, last, first, patr, role in staff_specs:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={
                    "last_name": last,
                    "first_name": first,
                    "patronymic": patr,
                    "role": role,
                    "phone": f"+79{random.randint(100000000, 999999999)}",
                },
            )
            if created:
                user.set_password("12345")
                user.save()
            users_by_login[username] = user

        # 2. Участки и комнаты
        sector_4, _ = Sector.objects.get_or_create(
            name="4 этаж правое крыло",
            defaults={"elder": users_by_login["starosta4"]},
        )
        sector_2, _ = Sector.objects.get_or_create(
            name="2 этаж левое крыло",
            defaults={"elder": users_by_login["starosta2"]},
        )

        rooms = []
        for num in ["403", "404", "428", "429", "430", "431", "432", "435"]:
            r, _ = Room.objects.get_or_create(
                number=num, defaults={"floor": 4, "sector": sector_4, "capacity": 3}
            )
            rooms.append(r)

        for num in ["201", "202", "205", "206", "207", "210"]:
            r, _ = Room.objects.get_or_create(
                number=num, defaults={"floor": 2, "sector": sector_2, "capacity": 3}
            )
            rooms.append(r)

        # 3. 30 студентов с реалистичными данными
        last_names = [
            "Иванов",
            "Петров",
            "Сидоров",
            "Кузнецов",
            "Попов",
            "Васильев",
            "Соколов",
            "Михайлов",
            "Новиков",
            "Федоров",
            "Морозов",
            "Волков",
            "Алексеев",
            "Лебедев",
            "Семенов",
            "Егоров",
            "Павлов",
            "Козлов",
            "Степанов",
            "Николаев",
            "Орлов",
            "Андреев",
            "Макаров",
            "Никитин",
            "Захаров",
            "Зайцев",
            "Соловьев",
            "Борисов",
            "Яковлев",
            "Григорьев",
        ]
        first_names = [
            "Максим",
            "Артем",
            "Даниил",
            "Кирилл",
            "Егор",
            "Илья",
            "Алина",
            "Анна",
            "Мария",
            "Дарья",
            "Софья",
            "Полина",
        ]
        institutes = ["ИХНМ", "ИУАИТ", "ИПТ", "ИХТИ", "ИУЭиС"]
        regions = [
            "Респ. Татарстан",
            "Респ. Башкортостан",
            "Ульяновская обл.",
            "Пермский край",
            "Тюмень",
            "Казахстан",
        ]
        funding_choices = [c[0] for c in StudentProfile.FundingType.choices]

        today = date.today()
        students = []

        for i in range(1, 31):
            username = f"student{i}"
            u, created = User.objects.get_or_create(
                username=username,
                defaults={
                    "last_name": last_names[i - 1],
                    "first_name": random.choice(first_names),
                    "patronymic": "Александрович" if i % 2 else "Сергеевна",
                    "role": User.Role.STUDENT,
                    "phone": f"+79{random.randint(100000000, 999999999)}",
                },
            )
            if created:
                u.set_password("12345")
                u.save()

            # У каждого 7-го студента делаем просрочку или долг (для красной подсветки)
            has_issue = i % 7 == 0
            profile, _ = StudentProfile.objects.get_or_create(
                user=u,
                defaults={
                    "room": rooms[(i - 1) % len(rooms)],
                    "institute": random.choice(institutes),
                    "group_number": f"{random.randint(21, 86)}1-{random.randint(10, 99)}",
                    "course": random.randint(1, 4),
                    "funding_type": random.choice(funding_choices),
                    "passport_number": f"{random.randint(4000, 9999)} {random.randint(100000, 999999)}",
                    "snils": f"{random.randint(100, 999)}-{random.randint(100, 999)}-{random.randint(100, 999)} {random.randint(10, 99)}",
                    "origin": random.choice(regions),
                    "birth_date": date(
                        random.randint(2003, 2008),
                        random.randint(1, 12),
                        random.randint(1, 28),
                    ),
                    "contract_number": f"{random.randint(400, 1300)}-с",
                    "check_in_date": date(today.year, 9, 1),
                    "med_086_date": None if has_issue else date(today.year, 8, 15),
                    "fluorography_until": (today - timedelta(days=10))
                    if has_issue
                    else (today + timedelta(days=200)),
                    "has_dermatologist": not has_issue,
                    "payment_amount": 0 if has_issue else 17000,
                    "in_folder": not has_issue,
                },
            )
            students.append(profile)

        # 4. Графики дежурств на текущий месяц + отметка выполненных дней
        for sec in [sector_4, sector_2]:
            generate_monthly_schedule(sec, today.year, today.month, user=sec.elder)
            DutyEntry.objects.filter(
                sector=sec,
                date__year=today.year,
                date__month=today.month,
                date__day__lte=min(today.day, 15),
            ).update(is_completed=True)

        # 5. Мероприятия и электронные явки
        events_data = [
            ("Квиз по мемам", Event.Category.CULTURAL, 5),
            ("Турнир по настольному теннису", Event.Category.SPORT, 8),
            ("Посвящение первокурсников", Event.Category.CULTURAL, 10),
            ("Генеральный сан. день", Event.Category.SANITARY, 5),
            ("Киновечер в актовом зале", Event.Category.CULTURAL, 4),
        ]
        for idx, (title, cat, pts) in enumerate(events_data):
            ev, _ = Event.objects.get_or_create(
                title=title,
                defaults={
                    "category": cat,
                    "date": today - timedelta(days=idx * 4 + 1),
                    "points": pts,
                    "created_by": users_by_login["kultorg"],
                },
            )
            # Случайно отмечаем 10–18 студентов на каждое мероприятие
            for st in random.sample(students, random.randint(10, 18)):
                EventAttendance.objects.get_or_create(
                    event=ev,
                    student=st,
                    defaults={
                        "points_awarded": pts,
                        "marked_by": users_by_login["kultorg"],
                    },
                )

        # 6. Акты о нарушениях (штраф -40 баллов)
        if not ViolationAct.objects.exists():
            reasons = [
                (
                    "Шум после 23:00",
                    "Громкая музыка в комнате после отбоя, жалоба соседей.",
                ),
                (
                    "Невынесенный мусор",
                    "Оставлен пакет с мусором в коридоре возле кухни.",
                ),
                (
                    "Нарушение пропускного режима",
                    "Попытка пройти в общежитие без пропуска.",
                ),
            ]
            for st, (reason, desc) in zip(random.sample(students, 3), reasons):
                ViolationAct.objects.create(
                    student=st,
                    reason=reason,
                    description=desc,
                    issued_by=users_by_login["predsedatel"],
                )

        # 7. Заявки на ремонт
        if not RepairRequest.objects.exists():
            repairs = [
                (
                    RepairRequest.Category.PLUMBING,
                    "Подтекает кран в умывальнике",
                    RepairRequest.Status.NEW,
                ),
                (
                    RepairRequest.Category.ELECTRICITY,
                    "Не работает розетка у окна",
                    RepairRequest.Status.IN_PROGRESS,
                ),
                (
                    RepairRequest.Category.FURNITURE,
                    "Сломалась петля дверцы шкафа",
                    RepairRequest.Status.DONE,
                ),
                (
                    RepairRequest.Category.OTHER,
                    "Плохо закрывается замок входной двери",
                    RepairRequest.Status.NEW,
                ),
            ]
            for st, (cat, desc, status) in zip(random.sample(students, 4), repairs):
                RepairRequest.objects.create(
                    author=st.user,
                    room=st.room,
                    category=cat,
                    description=desc,
                    status=status,
                )

        # 8. Журнал белья и Сметы профорга
        if not LinenRecord.objects.exists():
            for st in random.sample(students, 6):
                returned = random.choice([True, False])
                LinenRecord.objects.create(
                    student=st,
                    sets_count=1,
                    is_returned=returned,
                    returned_date=today if returned else None,
                    issued_by=users_by_login["zavhoz"],
                )

        if not BudgetItem.objects.exists():
            BudgetItem.objects.bulk_create(
                [
                    BudgetItem(
                        title="Призы и мерч на Квиз",
                        quantity=15,
                        estimated_cost=4500,
                        status=BudgetItem.Status.PURCHASED,
                        created_by=users_by_login["proforg"],
                    ),
                    BudgetItem(
                        title="Мячи и ракетки для настольного тенниса",
                        quantity=4,
                        estimated_cost=3200,
                        status=BudgetItem.Status.APPROVED,
                        created_by=users_by_login["proforg"],
                    ),
                    BudgetItem(
                        title="Канцелярия для студсовета",
                        quantity=1,
                        estimated_cost=1800,
                        status=BudgetItem.Status.PLANNED,
                        created_by=users_by_login["proforg"],
                    ),
                ]
            )

        # 9. Новости и Инфо/FAQ
        if not NewsPost.objects.exists():
            NewsPost.objects.create(
                title="Открыта запись на турнир по настольному теннису!",
                content="Собираемся в эту субботу в 18:00 в комнате отдыха. За участие начисляются баллы в аттестацию.",
                author=users_by_login["media"],
                is_pinned=True,
            )
            NewsPost.objects.create(
                title="Напоминание о санитарном дне",
                content="В четверг с 19:00 пройдет обход комнат сансектором. Просьба навести порядок заранее.",
                author=users_by_login["media"],
            )

        if not InfoArticle.objects.exists():
            InfoArticle.objects.bulk_create(
                [
                    InfoArticle(
                        title="Режим работы администрации",
                        content="Комендант принимает с Пн по Пт с 09:00 до 17:00 (обед 12:00–13:00).",
                        is_faq=False,
                        order=1,
                    ),
                    InfoArticle(
                        title="Правила дежурства на этаже",
                        content="Дежурство проходит с 23:00 до 00:00. Проверяется чистота на кухне и в умывальной комнате.",
                        is_faq=False,
                        order=2,
                    ),
                    InfoArticle(
                        title="Как подать заявку на ремонт?",
                        content="Перейдите в раздел «Ремонт» в верхнем меню, выберите категорию и опишите проблему. Заявка сразу попадет к завхозу.",
                        is_faq=True,
                        order=1,
                    ),
                    InfoArticle(
                        title="Что делать, если я не могу подежурить в свой день?",
                        content="Найдите замену среди соседей по этажу и заранее предупредите старосту своего крыла.",
                        is_faq=True,
                        order=2,
                    ),
                ]
            )

        self.stdout.write(self.style.SUCCESS("Готово! База успешно заполнена."))
        self.stdout.write(
            "Тестовые аккаунты (пароль 12345): komendant, predsedatel, starosta4, kultorg, proforg, zavhoz, student1"
        )
