from datetime import date

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.dateparse import parse_date


def _shift_years(d, years):
    if not d:
        return None
    if isinstance(d, str):
        d = parse_date(d)
        if not d:
            return None
    try:
        return d.replace(year=d.year + years)
    except ValueError:
        return d.replace(month=2, day=28, year=d.year + years)


class User(AbstractUser):
    class Role(models.TextChoices):
        STUDENT = "student", "Студент"
        COMMANDANT = "commandant", "Комендант"
        CHAIRMAN = "chairman", "Председатель студсовета"
        ELDER = "elder", "Староста"
        SANITARY = "sanitary", "Сансектор"
        CULTURAL = "cultural", "Культорг"
        SPORT = "sport", "Спорторг"
        MEDIA = "media", "Медийщик"
        PROFORG = "proforg", "Профорг"
        SECRETARY = "secretary", "Секретарь"
        MANAGER = "manager", "Завхоз"
        WATCHMAN = "watchman", "Вахтёр"

    patronymic = models.CharField("Отчество", max_length=150, blank=True)
    role = models.CharField(
        "Роль",
        max_length=20,
        choices=Role.choices,
        default=Role.STUDENT,
    )
    phone = models.CharField("Номер телефона", max_length=20, blank=True)
    telegram_id = models.BigIntegerField(
        "Telegram ID", null=True, blank=True, unique=True
    )
    vk_id = models.BigIntegerField("VK ID", null=True, blank=True, unique=True)
    vk_link_code = models.CharField("Код привязки VK", max_length=16, blank=True)
    notify_vk_enabled = models.BooleanField("Уведомления в ВК включены", default=True)
    notify_audit_alerts = models.BooleanField(
        "Аудит-алерты в ВК (для руководства)", default=True
    )

    class Meta:
        verbose_name = "Пользователь"
        verbose_name_plural = "Пользователи"

    @property
    def full_name(self):
        parts = [self.last_name, self.first_name, self.patronymic]
        return " ".join(p for p in parts if p) or self.username

    @property
    def is_student_council(self):
        """Является ли пользователь членом студсовета."""
        return self.role in {
            self.Role.CHAIRMAN,
            self.Role.ELDER,
            self.Role.SANITARY,
            self.Role.CULTURAL,
            self.Role.SPORT,
            self.Role.MEDIA,
            self.Role.PROFORG,
            self.Role.SECRETARY,
        }

    @property
    def can_view_activity_score(self):
        """Закрытый рейтинг активности видят все, кроме обычных студентов и вахтёров."""
        return self.role not in {self.Role.STUDENT, self.Role.WATCHMAN}

    @property
    def can_manage_schedules(self):
        return self.role in {self.Role.ELDER, self.Role.SANITARY, self.Role.CHAIRMAN}

    def __str__(self):
        return f"{self.full_name} ({self.get_role_display()})"


class Sector(models.Model):
    """Универсальная зона ответственности старосты (этаж, крыло, блок и т.д.)."""

    name = models.CharField("Название участка", max_length=100, unique=True)
    elder = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        limit_choices_to={"role": User.Role.ELDER},
        related_name="managed_sectors",
        verbose_name="Ответственный староста",
    )

    class Meta:
        verbose_name = "Участок (зона старосты)"
        verbose_name_plural = "Участки (зоны старост)"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Room(models.Model):
    number = models.CharField("Номер комнаты", max_length=15, unique=True)
    floor = models.PositiveSmallIntegerField("Этаж")
    sector = models.ForeignKey(
        Sector,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="rooms",
        verbose_name="Участок",
    )
    capacity = models.PositiveSmallIntegerField("Вместимость (мест)", default=3)

    class Meta:
        verbose_name = "Комната"
        verbose_name_plural = "Комнаты"
        ordering = ["floor", "number"]

    def __str__(self):
        return f"Комната {self.number} ({self.floor} этаж)"


class StudentProfile(models.Model):
    """Карточка проживающего (есть у обычных студентов и у членов студсовета)."""

    class FundingType(models.TextChoices):
        BUDGET = "budget", "Госбюджет"
        TARGET = "target", "Целевик"
        CONTRACT = "contract", "Внебюджет"
        STATE_LINE = "state_line", "Гослиния"

    class MaritalStatus(models.TextChoices):
        SINGLE = "single", "Холост / не замужем"
        MARRIED = "married", "Женат / замужем"

    class Gender(models.TextChoices):
        MALE = "M", "Мужской"
        FEMALE = "F", "Женский"

    gender = models.CharField(
        "Пол",
        max_length=1,
        choices=Gender.choices,
        blank=True,
        default="",
    )

    class ApprovalStatus(models.TextChoices):
        PENDING = "pending", "На проверке"
        APPROVED = "approved", "Одобрено"
        REJECTED = "rejected", "Отклонено"

    marital_status = models.CharField(
        "Семейное положение",
        max_length=15,
        choices=MaritalStatus.choices,
        default=MaritalStatus.SINGLE,
    )
    home_address = models.CharField("Домашний адрес", max_length=255, blank=True)
    dorm_number = models.PositiveSmallIntegerField("Номер ДАС", default=2)

    # Сканы документов при заселении
    photo = models.ImageField(
        "Фото 3×4", upload_to="student_docs/photos/", blank=True, null=True
    )
    doc_med_086 = models.FileField(
        "Справка 086/у", upload_to="student_docs/086/", blank=True, null=True
    )
    doc_payment_receipt = models.FileField(
        "Чек об оплате", upload_to="student_docs/payment/", blank=True, null=True
    )
    doc_passport = models.FileField(
        "Ксерокопия паспорта", upload_to="student_docs/passport/", blank=True, null=True
    )
    doc_fluorography = models.FileField(
        "Флюорография", upload_to="student_docs/fluro/", blank=True, null=True
    )
    doc_snils = models.FileField(
        "СНИЛС", upload_to="student_docs/snils/", blank=True, null=True
    )
    doc_dermatologist = models.FileField(
        "Справка от дерматолога", upload_to="student_docs/derma/", blank=True, null=True
    )
    pass_valid_until = models.DateField("Пропуск действует до", null=True, blank=True)

    approval_status = models.CharField(
        "Статус проверки",
        max_length=15,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.APPROVED,
    )

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="student_profile",
        verbose_name="Пользователь",
    )
    room = models.ForeignKey(
        Room,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="residents",
        verbose_name="Комната",
    )

    # Учебные данные
    institute = models.CharField("Институт", max_length=150, blank=True)
    group_number = models.CharField("Номер группы", max_length=30, blank=True)
    course = models.PositiveSmallIntegerField("Курс", default=1)
    funding_type = models.CharField(
        "Основа обучения",
        max_length=20,
        choices=FundingType.choices,
        default=FundingType.BUDGET,
    )

    # Личные данные и документы
    passport_number = models.CharField(
        "Серия и номер паспорта", max_length=30, blank=True
    )
    snils = models.CharField("СНИЛС", max_length=20, blank=True)
    origin = models.CharField("Регион / страна", max_length=150, blank=True)
    birth_date = models.DateField("Дата рождения", null=True, blank=True)
    contract_number = models.CharField("Номер договора", max_length=50, blank=True)
    check_in_date = models.DateField("Дата заселения", null=True, blank=True)
    in_folder = models.BooleanField("Документы в папке", default=False)

    # Обходной лист и архив выселения
    eviction_in_progress = models.BooleanField("Оформляется выселение", default=False)
    linen_returned = models.BooleanField("Постельное бельё сдано", default=False)
    room_inspected = models.BooleanField("Комната проверена и принята", default=False)
    room_inspected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inspected_evictions",
        verbose_name="Кто принял комнату",
    )
    eviction_date = models.DateField("Дата выселения", null=True, blank=True)
    eviction_reason = models.CharField("Причина выселения", max_length=200, blank=True)
    evicted_from_room = models.CharField(
        "Комната до выселения", max_length=20, blank=True
    )

    # Медицина
    med_086_date = models.DateField("Справка 086/у (от числа)", null=True, blank=True)
    fluorography_date = models.DateField(
        "Дата прохождения флюорографии", null=True, blank=True
    )
    fluorography_until = models.DateField(
        "Флюорография действительна до", null=True, blank=True
    )
    has_dermatologist = models.BooleanField("Справка от дерматолога", default=False)

    # Финансы и статус
    payment_amount = models.DecimalField(
        "Оплачено (руб.)", max_digits=10, decimal_places=2, default=0
    )
    is_evicted = models.BooleanField("Выселен", default=False)

    class Meta:
        verbose_name = "Карточка студента"
        verbose_name_plural = "Карточки студентов"

    def __str__(self):
        room_str = f"комн. {self.room.number}" if self.room else "без комнаты"
        return f"#{self.id} {self.user.full_name} ({room_str})"

    def save(self, *args, **kwargs):
        if self.fluorography_date:
            self.fluorography_until = _shift_years(self.fluorography_date, 1)
        elif self.fluorography_until:
            self.fluorography_date = _shift_years(self.fluorography_until, -1)

        from .utils import compress_uploaded_image

        for doc_attr in (
            "photo",
            "doc_med_086",
            "doc_payment_receipt",
            "doc_passport",
            "doc_fluorography",
            "doc_snils",
            "doc_dermatologist",
        ):
            compress_uploaded_image(
                getattr(self, doc_attr, None), max_side=1200, quality=84
            )
        super().save(*args, **kwargs)

    @property
    def effective_pass_valid_until(self):
        """Если дата не задана вручную — по умолчанию пропуск действует до 30 июня текущего учебного года."""
        if self.pass_valid_until:
            return self.pass_valid_until
        today = date.today()
        end_year = today.year + 1 if today.month >= 9 else today.year
        return date(end_year, 6, 30)

    @property
    def is_pass_valid(self):
        return (
            not self.is_evicted
            and self.approval_status == self.ApprovalStatus.APPROVED
            and self.effective_pass_valid_until >= date.today()
        )


class ViolationAct(models.Model):
    """Акты о правонарушениях (мусор, шум и т.д.)."""

    student = models.ForeignKey(
        StudentProfile,
        on_delete=models.CASCADE,
        related_name="acts",
        verbose_name="Студент",
    )
    date = models.DateField("Дата составления", auto_now_add=True)
    reason = models.CharField("Причина (мусор, шум и т.д.)", max_length=255)
    description = models.TextField("Подробности", blank=True)
    issued_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="issued_acts",
        verbose_name="Кто составил",
    )
    is_deleted = models.BooleanField("Удалён (в корзине)", default=False)
    deleted_at = models.DateTimeField("Дата удаления", null=True, blank=True)
    deleted_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="deleted_acts",
        verbose_name="Кто удалил",
    )

    class Meta:
        verbose_name = "Акт о правонарушении"
        verbose_name_plural = "Акты о правонарушениях"
        ordering = ["-date"]

    def __str__(self):
        return f"Акт от {self.date} — {self.student.user.full_name} ({self.reason})"


class DormSettings(models.Model):
    """Настройки брендинга общежития (White-label)."""

    dorm_name = models.CharField(
        "Название общежития", max_length=100, default="ДАС № 2"
    )
    university_name = models.CharField(
        "Название вуза (для бланков)",
        max_length=255,
        default="ФГБОУ ВО «КНИТУ»",
    )
    primary_color = models.CharField(
        "Основной акцентный цвет (HEX)",
        max_length=7,
        default="#dc3545",
        help_text="Например: #dc3545 (красный для ДАС-2) или #0d6efd (синий для ДАС-1)",
    )
    navbar_color = models.CharField(
        "Цвет верхней панели (HEX)",
        max_length=7,
        default="#212529",
    )
    logo_url = models.CharField(
        "Ссылка на логотип / талисман",
        max_length=300,
        blank=True,
        help_text="Путь к файлу (например, /static/img/logo.png) или полная ссылка https://...",
    )
    laundry_url = models.URLField(
        "Ссылка на прачечную (MyLaundry)",
        blank=True,
        default="https://washer.mylaundry.ru/device/pr8das2",
        help_text="Ссылка на терминал MyLaundry вашего общежития. Если оставить пустым — раздел «Прачечная» скроется.",
    )

    merch_milestone_step = models.PositiveSmallIntegerField(
        "Количество мероприятий до подарка (печатей)",
        default=5,
        help_text="Сколько отметок-печатей нужно собрать студенту для получения раздатки.",
    )

    class Meta:
        verbose_name = "Настройки брендинга"
        verbose_name_plural = "Настройки брендинга"

    def __str__(self):
        return f"Брендинг: {self.dorm_name}"

    @classmethod
    def get_solo(cls):
        obj = cls.objects.first()
        if obj is None:
            obj = cls.objects.create()
        return obj


class AuditLog(models.Model):
    """Журнал аудита критичных действий (безопасность и контроль 11 ролей)."""

    class Category(models.TextChoices):
        ROLE = "role", "Роли и студсовет"
        EVICTION = "eviction", "Заселение / выселение"
        ACT = "act", "Акты и штрафы"
        STUDENT = "student", "База студентов"
        SYSTEM = "system", "Система и бэкапы"

    actor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_logs",
        verbose_name="Кто выполнил",
    )
    category = models.CharField(
        "Раздел",
        max_length=20,
        choices=Category.choices,
        default=Category.SYSTEM,
    )
    action = models.CharField("Действие", max_length=200)
    details = models.TextField("Подробности", blank=True)
    ip_address = models.GenericIPAddressField("IP-адрес", null=True, blank=True)
    created_at = models.DateTimeField("Время", auto_now_add=True)

    class Meta:
        verbose_name = "Запись аудита"
        verbose_name_plural = "Журнал аудита"
        ordering = ["-created_at"]

    def __str__(self):
        who = self.actor.full_name if self.actor else "Система"
        return f"[{self.created_at:%d.%m.%Y %H:%M}] {who}: {self.action}"


class RoomTransferRequest(models.Model):
    """Заявка на переселение или обмен комнатой (с историей переездов)."""

    class Status(models.TextChoices):
        PENDING = "pending", "На рассмотрении"
        APPROVED = "approved", "Одобрено (переселён)"
        REJECTED = "rejected", "Отклонено"

    student = models.ForeignKey(
        StudentProfile,
        on_delete=models.CASCADE,
        related_name="transfer_requests",
        verbose_name="Студент",
    )
    from_room = models.ForeignKey(
        Room,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transfers_from",
        verbose_name="Текущая комната",
    )
    desired_room = models.ForeignKey(
        Room,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transfers_desired",
        verbose_name="Желаемая комната",
    )
    assigned_room = models.ForeignKey(
        Room,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transfers_assigned",
        verbose_name="Назначенная комната",
    )
    reason = models.TextField("Причина переселения / пожелания по соседям")
    status = models.CharField(
        "Статус", max_length=20, choices=Status.choices, default=Status.PENDING
    )
    decision_comment = models.CharField(
        "Комментарий администрации", max_length=255, blank=True
    )
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_transfers",
        verbose_name="Кто рассмотрел",
    )
    created_at = models.DateTimeField("Подана", auto_now_add=True)
    reviewed_at = models.DateTimeField("Рассмотрена", null=True, blank=True)

    class Meta:
        verbose_name = "Заявка на переселение"
        verbose_name_plural = "Заявки на переселение"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.user.full_name} ({self.get_status_display()})"


class GuestVisit(models.Model):
    """Электронный журнал гостей (для вахты)."""

    class Status(models.TextChoices):
        PENDING = "pending", "Ожидает одобрения"
        APPROVED = "approved", "Разрешён"
        REJECTED = "rejected", "Отклонён"

    host = models.ForeignKey(
        StudentProfile,
        on_delete=models.CASCADE,
        related_name="guest_visits",
        verbose_name="Принимающий студент",
    )
    guest_name = models.CharField("ФИО гостя", max_length=150)
    guest_doc = models.CharField(
        "Документ (серия/номер или студбилет)", max_length=100, blank=True
    )
    visit_date = models.DateField("Дата визита")
    time_from = models.TimeField("С какого времени", null=True, blank=True)
    time_to = models.TimeField("До какого времени", null=True, blank=True)
    purpose = models.CharField("Цель визита", max_length=200, blank=True)
    status = models.CharField(
        "Статус", max_length=20, choices=Status.choices, default=Status.PENDING
    )
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_guests",
        verbose_name="Кто согласовал",
    )
    arrived_at = models.DateTimeField("Время прихода", null=True, blank=True)
    left_at = models.DateTimeField("Время ухода", null=True, blank=True)
    created_at = models.DateTimeField("Создана", auto_now_add=True)
    pass_token = models.CharField("Токен QR-пропуска", max_length=32, blank=True)

    def save(self, *args, **kwargs):
        if not self.pass_token:
            import secrets

            self.pass_token = secrets.token_hex(8)
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = "Визит гостя"
        verbose_name_plural = "Журнал гостей"
        ordering = ["-visit_date", "-created_at"]

    def __str__(self):
        return f"{self.guest_name} к {self.host.user.full_name} ({self.visit_date:%d.%m.%Y})"


class ProfileChangeRequest(models.Model):
    """Заявка студента на смену фото 3×4 или обновление важного документа (с модерацией)."""

    class FieldChoice(models.TextChoices):
        PHOTO = "photo", "Фото 3×4"
        FLUOROGRAPHY = "doc_fluorography", "Флюорография"
        MED_086 = "doc_med_086", "Справка 086/у"
        PAYMENT = "doc_payment_receipt", "Чек об оплате"
        DERMA = "doc_dermatologist", "Справка от дерматолога"
        PASSPORT = "doc_passport", "Паспорт"
        SNILS = "doc_snils", "СНИЛС"

    class Status(models.TextChoices):
        PENDING = "pending", "На проверке"
        APPROVED = "approved", "Одобрено"
        REJECTED = "rejected", "Отклонено"

    student = models.ForeignKey(
        StudentProfile,
        on_delete=models.CASCADE,
        related_name="change_requests",
        verbose_name="Студент",
    )
    field_name = models.CharField(
        "Что меняется", max_length=30, choices=FieldChoice.choices
    )
    new_file = models.FileField("Новый файл", upload_to="student_docs/pending_changes/")
    new_date = models.DateField(
        "Новая дата справки (если применимо)", null=True, blank=True
    )
    comment = models.CharField("Комментарий студента", max_length=255, blank=True)
    status = models.CharField(
        "Статус", max_length=20, choices=Status.choices, default=Status.PENDING
    )
    decision_comment = models.CharField(
        "Причина отклонения / комментарий", max_length=255, blank=True
    )
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_profile_changes",
        verbose_name="Кто проверил",
    )
    created_at = models.DateTimeField("Отправлено", auto_now_add=True)
    reviewed_at = models.DateTimeField("Проверено", null=True, blank=True)

    class Meta:
        verbose_name = "Заявка на смену фото/документа"
        verbose_name_plural = "Модерация фото и документов"
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        from .utils import compress_uploaded_image

        compress_uploaded_image(self.new_file, max_side=1200, quality=84)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.student.user.full_name} — {self.get_field_name_display()} ({self.get_status_display()})"


class FireAlarmZone(models.Model):
    """Справочник датчиков / шлейфов пожарной сигнализации (для вахты)."""

    zone_code = models.CharField(
        "Название / номер датчика (напр. Аврора 12)", max_length=80, unique=True
    )
    location = models.CharField(
        "Место расположения (напр. Комната 103 / Кухня ПК)", max_length=200
    )
    floor = models.PositiveSmallIntegerField("Этаж", default=1)
    sensor_type = models.CharField(
        "Тип датчика", max_length=80, blank=True, default="Дымовой"
    )
    notes = models.CharField(
        "Примечание (ключ, щиток и т.д.)", max_length=200, blank=True
    )

    class Meta:
        verbose_name = "Датчик пожарной сигнализации"
        verbose_name_plural = "Справочник пожарной сигнализации (АПС)"
        ordering = ["floor", "zone_code"]

    def __str__(self):
        return f"{self.zone_code} — {self.location}"


class WatchmanShift(models.Model):
    """График смен вахтёров."""

    class ShiftType(models.TextChoices):
        FULL_DAY = "24h", "Сутки (08:00–08:00)"
        DAY = "day", "Дневная (08:00–20:00)"
        NIGHT = "night", "Ночная (20:00–08:00)"

    date = models.DateField("Дата смены")
    watchman = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        limit_choices_to={"role": User.Role.WATCHMAN},
        related_name="watchman_shifts",
        verbose_name="Аккаунт вахтёра (необязательно)",
    )
    watchman_name = models.CharField("ФИО вахтёра", max_length=150)
    shift_type = models.CharField(
        "Смена", max_length=10, choices=ShiftType.choices, default=ShiftType.FULL_DAY
    )
    notes = models.CharField("Примечание / телефон", max_length=150, blank=True)

    class Meta:
        verbose_name = "Смена вахтёра"
        verbose_name_plural = "График смен вахтёров"
        ordering = ["date", "shift_type"]

    def __str__(self):
        return f"{self.date:%d.%m.%Y} — {self.watchman_name} ({self.get_shift_type_display()})"
