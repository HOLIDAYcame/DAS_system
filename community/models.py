import math

from django.conf import settings
from django.db import models

from accounts.models import Sector, StudentProfile


class Event(models.Model):
    class Category(models.TextChoices):
        CULTURAL = "cultural", "Культурное (культорг)"
        SPORT = "sport", "Спортивное (спорторг)"
        SANITARY = "sanitary", "Сан. день (сансектор)"
        GENERAL = "general", "Общее собрание"
        OTHER = "other", "Другое"

    title = models.CharField("Название мероприятия", max_length=200)
    category = models.CharField(
        "Категория",
        max_length=20,
        choices=Category.choices,
        default=Category.CULTURAL,
    )
    date = models.DateField("Дата проведения")
    location = models.CharField("Место проведения", max_length=150, blank=True)
    description = models.TextField("Описание", blank=True)
    points = models.PositiveSmallIntegerField("Баллы за посещение", default=5)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Организатор",
    )
    qr_checkin_open = models.BooleanField("QR-регистрация открыта", default=False)
    checkin_pin = models.CharField("PIN-код для отметки", max_length=6, blank=True)
    checkin_token = models.CharField("Токен QR-кода", max_length=32, blank=True)

    class Meta:
        verbose_name = "Мероприятие"
        verbose_name_plural = "Мероприятия"
        ordering = ["-date"]

    def __str__(self):
        return f"{self.title} ({self.date.strftime('%d.%m.%Y')})"


class EventAttendance(models.Model):
    """Электронный явочный лист (замена бумажным спискам)."""

    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="attendances",
        verbose_name="Мероприятие",
    )
    student = models.ForeignKey(
        StudentProfile,
        on_delete=models.CASCADE,
        related_name="event_attendances",
        verbose_name="Студент",
    )
    points_awarded = models.SmallIntegerField("Начислено баллов", default=5)
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Кто отметил",
    )
    marked_at = models.DateTimeField("Время отметки", auto_now_add=True)
    via_qr = models.BooleanField("Отметился по QR", default=False)

    class Meta:
        verbose_name = "Явка на мероприятие"
        verbose_name_plural = "Явочные листы"
        unique_together = ("event", "student")

    def __str__(self):
        return f"{self.student.user.full_name} — {self.event.title} (+{self.points_awarded})"


class NewsPost(models.Model):
    """Посты и объявления (медийщик / студсовет)."""

    title = models.CharField("Заголовок", max_length=200)
    content = models.TextField("Текст поста")
    image = models.ImageField(
        "Изображение", upload_to="news_images/", blank=True, null=True
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Автор",
    )
    is_pinned = models.BooleanField("Закрепить", default=False)
    created_at = models.DateTimeField("Опубликовано", auto_now_add=True)

    class Meta:
        verbose_name = "Новость / Пост"
        verbose_name_plural = "Новости и посты"
        ordering = ["-is_pinned", "-created_at"]

    def save(self, *args, **kwargs):
        from accounts.utils import compress_uploaded_image

        compress_uploaded_image(self.image, max_side=1280, quality=82)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class Budget(models.Model):
    """Отдельный документ сметы (профорг / студсовет)."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        APPROVED = "approved", "Утверждена"
        COMPLETED = "completed", "Выполнена"

    title = models.CharField("Название сметы", max_length=200)
    event = models.ForeignKey(
        Event,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="budgets",
        verbose_name="Мероприятие (необязательно)",
    )
    status = models.CharField(
        "Статус",
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    notes = models.TextField("Обоснование / примечание", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Составил",
    )
    created_at = models.DateTimeField("Дата создания", auto_now_add=True)

    class Meta:
        verbose_name = "Смета"
        verbose_name_plural = "Сметы"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} ({self.created_at.strftime('%d.%m.%Y')})"

    @property
    def total_cost(self):
        return sum((item.estimated_cost for item in self.items.all()), 0)


class BudgetItem(models.Model):
    """Позиция внутри сметы."""

    class Status(models.TextChoices):
        PLANNED = "planned", "Запланировано"
        APPROVED = "approved", "Утверждено"
        PURCHASED = "purchased", "Закуплено"

    budget = models.ForeignKey(
        Budget,
        on_delete=models.CASCADE,
        related_name="items",
        null=True,
        blank=True,
        verbose_name="Смета",
    )
    title = models.CharField("Наименование (раздатка / инвентарь)", max_length=200)
    quantity = models.PositiveIntegerField("Количество", default=1)
    unit = models.CharField("Ед. изм.", max_length=30, default="шт.", blank=True)
    unit_price = models.DecimalField(
        "Цена за ед. (руб.)", max_digits=10, decimal_places=2, default=0
    )
    estimated_cost = models.DecimalField(
        "Сумма (руб.)", max_digits=10, decimal_places=2, default=0
    )
    status = models.CharField(
        "Статус", max_length=20, choices=Status.choices, default=Status.PLANNED
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Ответственный",
    )
    created_at = models.DateTimeField("Дата", auto_now_add=True)

    class Meta:
        verbose_name = "Позиция сметы"
        verbose_name_plural = "Позиции смет"
        ordering = ["id"]

    def __str__(self):
        return f"{self.title} — {self.estimated_cost} ₽"


class InfoArticle(models.Model):
    """Важная информация об общежитии и FAQ."""

    title = models.CharField("Заголовок / Вопрос", max_length=255)
    content = models.TextField("Текст / Ответ")
    is_faq = models.BooleanField("Это вопрос из FAQ", default=False)
    is_guide = models.BooleanField("Для вкладки «Гид первокурсника»", default=False)
    order = models.PositiveSmallIntegerField("Порядок вывода", default=0)

    class Meta:
        verbose_name = "Статья / FAQ"
        verbose_name_plural = "Инфо об общежитии и FAQ"
        ordering = ["order", "id"]

    def __str__(self):
        return self.title


class Notification(models.Model):
    """Официальные уведомления и рассылки от студсовета / администрации."""

    class Category(models.TextChoices):
        INFO = "info", "Информация"
        EVENT = "event", "Мероприятие"
        SUMMON = "summon", "Вызов в студсовет"
        WARNING = "warning", "Важно / Предупреждение"
        OTHER = "other", "Другое"

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name="Получатель",
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sent_notifications",
        verbose_name="Отправитель",
    )
    category = models.CharField(
        "Тип",
        max_length=20,
        choices=Category.choices,
        default=Category.INFO,
    )
    title = models.CharField("Заголовок", max_length=200)
    message = models.TextField("Текст уведомления")
    is_read = models.BooleanField("Прочитано", default=False)
    created_at = models.DateTimeField("Отправлено", auto_now_add=True)

    class Meta:
        verbose_name = "Уведомление"
        verbose_name_plural = "Уведомления и рассылки"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} → {self.recipient.full_name}"


class DirectMessage(models.Model):
    """Личные сообщения между пользователями."""

    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sent_messages",
        verbose_name="Отправитель",
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="received_messages",
        verbose_name="Получатель",
    )
    text = models.TextField("Сообщение")
    is_read = models.BooleanField("Прочитано", default=False)
    created_at = models.DateTimeField("Время", auto_now_add=True)

    class Meta:
        verbose_name = "Личное сообщение"
        verbose_name_plural = "Личные сообщения"
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.sender.full_name} → {self.recipient.full_name}"


class CouncilMember(models.Model):
    """Карточка члена студенческого совета для карусели в разделе Инфо."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="council_card",
        verbose_name="Аккаунт пользователя",
    )
    full_name = models.CharField("ФИО / Имя", max_length=150)
    role_title = models.CharField("Должность", max_length=150)
    room_number = models.CharField("Комната / Место", max_length=50, blank=True)
    phone = models.CharField("Телефон", max_length=30, blank=True)
    vk_url = models.URLField("Ссылка на ВК", blank=True)
    tg_url = models.URLField("Ссылка на Telegram", blank=True)
    photo = models.ImageField(
        "Загрузить фото", upload_to="council_photos/", blank=True, null=True
    )
    photo_url = models.CharField(
        "Фото (URL или путь /static/...)",
        max_length=300,
        blank=True,
        help_text="Можно вставить ссылку на фото из ВК или путь к файлу в static.",
    )
    order = models.PositiveSmallIntegerField("Порядок показа", default=0)

    class Meta:
        verbose_name = "Член студсовета"
        verbose_name_plural = "Состав студсовета"
        ordering = ["order", "full_name"]

    @property
    def display_photo_url(self):
        if self.photo:
            return self.photo.url
        return self.photo_url

    def save(self, *args, **kwargs):
        from accounts.utils import compress_uploaded_image

        compress_uploaded_image(self.photo, max_side=900, quality=84)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.role_title} — {self.full_name}"


class EventRaffleWinner(models.Model):
    """Победители розыгрыша, призовых мест и выданной раздатки на мероприятии."""

    class AwardType(models.TextChoices):
        RAFFLE = "raffle", "Розыгрыш"
        PLACE = "place", "Призовое место"
        ACTIVE = "active", "За активность"

    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="raffle_winners",
        verbose_name="Мероприятие",
    )
    student = models.ForeignKey(
        StudentProfile,
        on_delete=models.CASCADE,
        related_name="raffle_wins",
        verbose_name="Победитель",
    )
    award_type = models.CharField(
        "Категория награды",
        max_length=20,
        choices=AwardType.choices,
        default=AwardType.RAFFLE,
    )
    prize = models.CharField(
        "Приз / раздатка", max_length=200, default="Раздатка от студсовета"
    )
    quantity = models.PositiveSmallIntegerField("Количество", default=1)
    drawn_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Кто оформил",
    )
    created_at = models.DateTimeField("Время", auto_now_add=True)

    class Meta:
        verbose_name = "Выдача приза / победитель"
        verbose_name_plural = "Победители и выдача раздатки"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.user.full_name} — {self.prize} ×{self.quantity} ({self.event.title})"


class MerchReward(models.Model):
    """Цифровая карта активности: право на раздатку за каждые 5 мероприятий."""

    student = models.ForeignKey(
        StudentProfile,
        on_delete=models.CASCADE,
        related_name="merch_rewards",
        verbose_name="Студент",
    )
    milestone = models.PositiveIntegerField("Порог мероприятий (5, 10, 15...)")
    is_claimed = models.BooleanField("Раздатка выдана", default=False)
    prize_given = models.CharField("Что выдано", max_length=200, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Кто выдал",
    )
    claimed_at = models.DateTimeField("Дата выдачи", null=True, blank=True)
    created_at = models.DateTimeField("Начислено", auto_now_add=True)

    class Meta:
        verbose_name = "Раздатка за активность"
        verbose_name_plural = "Раздатка за каждые 5 мероприятий"
        unique_together = ("student", "milestone")
        ordering = ["is_claimed", "-created_at"]

    def __str__(self):
        status = "Выдано" if self.is_claimed else "Ожидает выдачи"
        return f"{self.student.user.full_name} ({self.milestone} мер.) — {status}"


class WorkPlan(models.Model):
    """План работы Студенческого Совета на учебный год."""

    academic_year = models.CharField("Учебный год", max_length=30, default="2026-2027")
    left_approver_title = models.CharField(
        "Должность (Согласовано)", max_length=120, default="Начальник ЦСР"
    )
    left_approver_name = models.CharField(
        "ФИО (Согласовано)", max_length=120, default="М.В. Журавлева"
    )
    right_approver_title = models.CharField(
        "Должность (Утверждаю)", max_length=120, default="Начальник УМПиСР"
    )
    right_approver_name = models.CharField(
        "ФИО (Утверждаю)", max_length=120, default="Р.А. Тоньшев"
    )
    signatories = models.TextField(
        "Подписи внизу (формат: Должность | ФИО с новой строки)",
        blank=True,
        default=(
            "Отв. по ВСР в ДАС ИХНМ | Косенков Д.В.\n"
            "Отв. по ВСР в ДАС ИУАИТ | Михайлова С.В.\n"
            "Председатель СтудСовета ДАС №2 | Симонова Е.С."
        ),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Создал",
    )
    created_at = models.DateTimeField("Создан", auto_now_add=True)

    class Meta:
        verbose_name = "План работы СС"
        verbose_name_plural = "Планы работы СС"
        ordering = ["-created_at"]

    def __str__(self):
        return f"План работы на {self.academic_year} уч. год"


class WorkPlanItem(models.Model):
    """Пункт мероприятия в плане работы студсовета."""

    class Section(models.TextChoices):
        ORG = "1_org", "1. Организационная работа"
        SOCIAL = "2_social", "2. Социальная работа"
        PREVENTIVE = "3_preventive", "3. Профилактическая работа"
        PATRIOTIC = "4_patriotic", "4. Патриотическая работа"
        CULTURAL = "5_cultural", "5. Культурно-массовая работа"
        SPORT = "6_sport", "6. Спортивная работа"

    plan = models.ForeignKey(
        WorkPlan,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="План работы",
    )
    section = models.CharField(
        "Раздел",
        max_length=20,
        choices=Section.choices,
        default=Section.CULTURAL,
    )
    title = models.CharField("Наименование мероприятия", max_length=300)
    timeframe = models.CharField("Сроки проведения", max_length=120, default="Сентябрь")
    location = models.CharField(
        "Место проведения", max_length=150, default="Красный Уголок, ДАС №2"
    )
    responsible = models.CharField("Ответственные", max_length=250)
    order = models.PositiveSmallIntegerField("Порядок", default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Добавил",
    )

    class Meta:
        verbose_name = "Пункт плана работы"
        verbose_name_plural = "Пункты плана работы"
        ordering = ["section", "order", "id"]

    def __str__(self):
        return f"[{self.get_section_display()}] {self.title}"


class ElectionConference(models.Model):
    """Отчётно-выборная конференция (ОВК)."""

    title = models.CharField(
        "Название конференции",
        max_length=255,
        default="Отчётно-выборная конференция ДАС № 2",
    )
    date = models.DateField("Дата проведения")
    location = models.CharField(
        "Место проведения", max_length=150, default="Красный Уголок, ДАС № 2"
    )
    total_delegates = models.PositiveIntegerField(
        "Всего делегатов по списку", default=30
    )
    present_delegates = models.PositiveIntegerField("Присутствует делегатов", default=0)
    guests = models.TextField(
        "Приглашённые лица (каждый с новой строки)",
        blank=True,
        default=(
            "Косенков Дмитрий Валерьевич, ответственный по воспитательной работе ИХНМ в ДАС №2\n"
            "Михайлова Светлана Владимировна, ответственный по воспитательной работе ИУАИТ в ДАС №2\n"
            "Егорова Резеда Ринатовна, заведующая ДАС №2"
        ),
    )
    agenda = models.TextField(
        "Повестка дня (каждый пункт с новой строки)",
        blank=True,
        default=(
            "1. Отчёт о работе Студенческого совета и старост этажей.\n"
            "2. Выборы старост этажей / Председателя Студенческого совета.\n"
            "3. Разное."
        ),
    )
    is_visible = models.BooleanField("Показывать вкладку ОВК в меню", default=False)
    is_voting_open = models.BooleanField("Голосование открыто", default=False)
    results_published = models.BooleanField(
        "Опубликовать итоги студентам", default=False
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Создал",
    )
    created_at = models.DateTimeField("Создана", auto_now_add=True)

    class Meta:
        verbose_name = "Конференция ОВК"
        verbose_name_plural = "Конференции ОВК"
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"{self.title} ({self.date.strftime('%d.%m.%Y')})"

    @property
    def quorum_required(self):
        return math.ceil(self.total_delegates * 2 / 3) if self.total_delegates else 0

    @property
    def has_quorum(self):
        return (
            self.total_delegates > 0 and self.present_delegates >= self.quorum_required
        )


class ElectionPoll(models.Model):
    """Отдельный бюллетень / вопрос голосования внутри ОВК."""

    conference = models.ForeignKey(
        ElectionConference,
        on_delete=models.CASCADE,
        related_name="polls",
        verbose_name="Конференция",
    )
    title = models.CharField(
        "Вопрос / должность (напр. Выборы старосты 1 этажа)", max_length=255
    )
    sector = models.ForeignKey(
        Sector,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Участок (пусто = весь ДАС)",
    )
    is_open = models.BooleanField("Бюллетень открыт", default=True)
    order = models.PositiveSmallIntegerField("Порядок", default=0)

    class Meta:
        verbose_name = "Бюллетень ОВК"
        verbose_name_plural = "Бюллетени ОВК"
        ordering = ["order", "id"]

    def __str__(self):
        scope = self.sector.name if self.sector else "Весь ДАС"
        return f"{self.title} ({scope})"


class ElectionCandidate(models.Model):
    """Кандидат или вариант ответа в бюллетене ОВК."""

    poll = models.ForeignKey(
        ElectionPoll,
        on_delete=models.CASCADE,
        related_name="candidates",
        verbose_name="Бюллетень",
    )
    name = models.CharField("ФИО кандидата / вариант", max_length=200)
    description = models.CharField(
        "Комната, курс или тезис (необязательно)", max_length=255, blank=True
    )

    class Meta:
        verbose_name = "Кандидат ОВК"
        verbose_name_plural = "Кандидаты ОВК"
        ordering = ["id"]

    def __str__(self):
        return f"{self.name} — {self.poll.title}"


class ElectionVoter(models.Model):
    """Факт участия студента в голосовании (без привязки к выбранному кандидату)."""

    poll = models.ForeignKey(
        ElectionPoll, on_delete=models.CASCADE, related_name="voters"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ovk_votes"
    )
    voted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Отметка об участии в ОВК"
        verbose_name_plural = "Участники голосования ОВК"
        unique_together = ("poll", "user")


class ElectionBallot(models.Model):
    """Анонимный бюллетень (намеренно без user_id и без timestamp)."""

    poll = models.ForeignKey(
        ElectionPoll, on_delete=models.CASCADE, related_name="ballots"
    )
    candidate = models.ForeignKey(
        ElectionCandidate, on_delete=models.CASCADE, related_name="ballots"
    )

    class Meta:
        verbose_name = "Анонимный бюллетень"
        verbose_name_plural = "Анонимные бюллетени"


class NormativeDocument(models.Model):
    """Нормативная база и шпаргалки («Правовуха») для студсовета."""

    class Category(models.TextChoices):
        LAW = "law", "Федеральные законы (273-ФЗ, ЖК РФ)"
        PAYMENT = "payment", "Оплата, тарифы и льготы"
        SANPIN = "sanpin", "СанПиН и санитарные нормы"
        DISCIPLINE = "discipline", "Права, дисциплина и положение"
        LOCAL = "local", "Локальные акты КНИТУ / ДАС"
        PROTOCOL = "protocol", "Протоколы заседаний СС"
        EVENT_DOCS = "event_docs", "Положения и отчёты мероприятий"

    category = models.CharField(
        "Раздел",
        max_length=20,
        choices=Category.choices,
        default=Category.LAW,
    )
    title = models.CharField("Название документа / статьи", max_length=255)
    doc_number = models.CharField(
        "Номер и дата (необязательно)", max_length=120, blank=True
    )
    summary = models.TextField("Ключевые тезисы (шпаргалка)")
    file = models.FileField(
        "Полный файл (.docx / .pdf)", upload_to="normative_docs/", blank=True, null=True
    )
    order = models.PositiveSmallIntegerField("Порядок", default=0)
    created_at = models.DateTimeField("Добавлен", auto_now_add=True)

    class Meta:
        verbose_name = "Нормативный документ"
        verbose_name_plural = "Нормативная база (Правовуха)"
        ordering = ["category", "order", "id"]

    def __str__(self):
        return self.title


class QuizQuestion(models.Model):
    """Банк вопросов по «Правовухе» и СанПиН для ежедневного теста СС."""

    class Option(models.TextChoices):
        A = "A", "Вариант A"
        B = "B", "Вариант B"
        C = "C", "Вариант C"
        D = "D", "Вариант D"

    topic = models.CharField("Тема", max_length=120, default="Правовуха")
    question_text = models.TextField("Текст вопроса")
    option_a = models.CharField("Вариант A", max_length=255)
    option_b = models.CharField("Вариант B", max_length=255)
    option_c = models.CharField("Вариант C", max_length=255)
    option_d = models.CharField("Вариант D (необязательно)", max_length=255, blank=True)
    correct_option = models.CharField(
        "Правильный ответ", max_length=1, choices=Option.choices
    )
    explanation = models.TextField("Пояснение / ссылка на статью", blank=True)
    is_active = models.BooleanField("Активен", default=True)

    class Meta:
        verbose_name = "Вопрос теста СС"
        verbose_name_plural = "Тесты по Правовухе (СС)"
        ordering = ["id"]

    def __str__(self):
        return f"[{self.topic}] {self.question_text[:60]}"

    def get_options(self):
        opts = [("A", self.option_a), ("B", self.option_b), ("C", self.option_c)]
        if self.option_d:
            opts.append(("D", self.option_d))
        return opts


class QuizAnswer(models.Model):
    """Ответ члена студсовета на «Вопрос дня» (для рейтинга месяца)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="quiz_answers",
        verbose_name="Участник СС",
    )
    question = models.ForeignKey(
        QuizQuestion,
        on_delete=models.CASCADE,
        related_name="answers",
        verbose_name="Вопрос",
    )
    selected_option = models.CharField("Выбранный ответ", max_length=1)
    is_correct = models.BooleanField("Верно", default=False)
    answered_date = models.DateField("Дата ответа", auto_now_add=True)

    class Meta:
        verbose_name = "Ответ на вопрос дня"
        verbose_name_plural = "Ответы на вопросы дня (СС)"
        unique_together = ("user", "answered_date")
        ordering = ["-answered_date", "-id"]


class DashboardPoll(models.Model):
    """Опросник на Главной странице для студентов."""

    title = models.CharField("Вопрос опроса", max_length=255)
    description = models.CharField(
        "Пояснение (необязательно)", max_length=255, blank=True
    )
    is_active = models.BooleanField("Показывать на Главной", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Создал",
    )
    created_at = models.DateTimeField("Создан", auto_now_add=True)

    class Meta:
        verbose_name = "Опрос на Главной"
        verbose_name_plural = "Опросы на Главной"
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class DashboardPollOption(models.Model):
    """Вариант ответа в опросе на Главной."""

    poll = models.ForeignKey(
        DashboardPoll,
        on_delete=models.CASCADE,
        related_name="options",
        verbose_name="Опрос",
    )
    text = models.CharField("Вариант ответа", max_length=200)

    class Meta:
        verbose_name = "Вариант опроса"
        verbose_name_plural = "Варианты опросов"
        ordering = ["id"]

    def __str__(self):
        return self.text


class DashboardPollVote(models.Model):
    """Голос студента в опросе на Главной."""

    poll = models.ForeignKey(
        DashboardPoll, on_delete=models.CASCADE, related_name="votes"
    )
    option = models.ForeignKey(
        DashboardPollOption, on_delete=models.CASCADE, related_name="votes"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="poll_votes"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("poll", "user")


class Initiative(models.Model):
    """Предложка инициатив ДАС и анонимные обращения к руководству."""

    class Status(models.TextChoices):
        NEW = "new", "На рассмотрении"
        IN_PROGRESS = "in_progress", "В работе"
        DONE = "done", "Реализовано"
        REJECTED = "rejected", "Отклонено"

    title = models.CharField("Заголовок идеи / обращения", max_length=200)
    description = models.TextField("Подробное описание")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="initiatives",
        verbose_name="Автор (пусто при анонимном обращении)",
    )
    is_anonymous_appeal = models.BooleanField(
        "Анонимное обращение (видно только председателю и коменданту)",
        default=False,
    )
    status = models.CharField(
        "Статус", max_length=20, choices=Status.choices, default=Status.NEW
    )
    staff_reply = models.TextField("Ответ студсовета / коменданта", blank=True)
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        verbose_name = "Инициатива / Обращение"
        verbose_name_plural = "Предложка и обращения"
        ordering = ["-created_at"]

    def __str__(self):
        prefix = "[Анонимно] " if self.is_anonymous_appeal else ""
        return f"{prefix}{self.title}"


class InitiativeVote(models.Model):
    """Голос (лайк) студента за инициативу."""

    initiative = models.ForeignKey(
        Initiative,
        on_delete=models.CASCADE,
        related_name="votes",
        verbose_name="Инициатива",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="initiative_votes",
        verbose_name="Пользователь",
    )
    created_at = models.DateTimeField("Дата", auto_now_add=True)

    class Meta:
        verbose_name = "Голос за инициативу"
        verbose_name_plural = "Голоса за инициативы"
        unique_together = ("initiative", "user")


class BoardPost(models.Model):
    """Бюро находок и Барахолка ДАС."""

    class Category(models.TextChoices):
        LOST = "lost", "Потерял"
        FOUND = "found", "Нашёл"
        GIVEAWAY = "giveaway", "Отдам даром"
        SELL = "sell", "Продам"

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="board_posts",
        verbose_name="Автор",
    )
    category = models.CharField(
        "Категория",
        max_length=20,
        choices=Category.choices,
        default=Category.LOST,
    )
    title = models.CharField("Заголовок", max_length=200)
    description = models.TextField("Описание")
    price = models.CharField("Цена (если продажа)", max_length=50, blank=True)
    image = models.ImageField(
        "Фотография", upload_to="board_images/", blank=True, null=True
    )
    is_closed = models.BooleanField("Закрыто / неактуально", default=False)
    created_at = models.DateTimeField("Опубликовано", auto_now_add=True)

    class Meta:
        verbose_name = "Объявление (Бюро / Барахолка)"
        verbose_name_plural = "Бюро находок и Барахолка"
        ordering = ["is_closed", "-created_at"]

    def save(self, *args, **kwargs):
        from accounts.utils import compress_uploaded_image

        compress_uploaded_image(self.image, max_side=1280, quality=82)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"[{self.get_category_display()}] {self.title}"
