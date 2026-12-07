from django.conf import settings
from django.db import models
from accounts.models import StudentProfile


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
    image = models.ImageField("Изображение", upload_to="news_images/", blank=True, null=True)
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
    unit_price = models.DecimalField("Цена за ед. (руб.)", max_digits=10, decimal_places=2, default=0)
    estimated_cost = models.DecimalField("Сумма (руб.)", max_digits=10, decimal_places=2, default=0)
    status = models.CharField("Статус", max_length=20, choices=Status.choices, default=Status.PLANNED)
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
    full_name = models.CharField("ФИО / Имя", max_length=150)
    role_title = models.CharField("Должность", max_length=150)
    room_number = models.CharField("Комната / Место", max_length=50, blank=True)
    phone = models.CharField("Телефон", max_length=30, blank=True)
    vk_url = models.URLField("Ссылка на ВК", blank=True)
    tg_url = models.URLField("Ссылка на Telegram", blank=True)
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
    prize = models.CharField("Приз / раздатка", max_length=200, default="Раздатка от студсовета")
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
    left_approver_title = models.CharField("Должность (Согласовано)", max_length=120, default="Начальник ЦСР")
    left_approver_name = models.CharField("ФИО (Согласовано)", max_length=120, default="М.В. Журавлева")
    right_approver_title = models.CharField("Должность (Утверждаю)", max_length=120, default="Начальник УМПиСР")
    right_approver_name = models.CharField("ФИО (Утверждаю)", max_length=120, default="Р.А. Тоньшев")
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
    location = models.CharField("Место проведения", max_length=150, default="Красный Уголок, ДАС №2")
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