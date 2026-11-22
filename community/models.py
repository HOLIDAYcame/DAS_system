from django.conf import settings
from django.db import models
from accounts.models import StudentProfile


class Event(models.Model):
    class Category(models.TextChoices):
        CULTURAL = "cultural", "Культурное (культорг)"
        SPORT = "sport", "Спортивное (спорторг)"
        SANITARY = "sanitary", "Сан. день (сансектор)"
        GENERAL = "general", "Общее собрание"

    title = models.CharField("Название мероприятия", max_length=200)
    category = models.CharField(
        "Категория",
        max_length=20,
        choices=Category.choices,
        default=Category.CULTURAL,
    )
    date = models.DateField("Дата проведения")
    description = models.TextField("Описание", blank=True)
    points = models.PositiveSmallIntegerField("Баллы за посещение", default=5)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Организатор",
    )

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


class BudgetItem(models.Model):
    """Смета и раздатка (профорг)."""
    class Status(models.TextChoices):
        PLANNED = "planned", "Запланировано"
        APPROVED = "approved", "Утверждено"
        PURCHASED = "purchased", "Закуплено"

    title = models.CharField("Наименование (раздатка / инвентарь)", max_length=200)
    quantity = models.PositiveIntegerField("Количество", default=1)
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
        verbose_name_plural = "Сметы и раздатка"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} — {self.estimated_cost} ₽"


class InfoArticle(models.Model):
    """Важная информация об общежитии и FAQ."""
    title = models.CharField("Заголовок / Вопрос", max_length=255)
    content = models.TextField("Текст / Ответ")
    is_faq = models.BooleanField("Это вопрос из FAQ", default=False)
    order = models.PositiveSmallIntegerField("Порядок вывода", default=0)

    class Meta:
        verbose_name = "Статья / FAQ"
        verbose_name_plural = "Инфо об общежитии и FAQ"
        ordering = ["order", "id"]

    def __str__(self):
        return self.title