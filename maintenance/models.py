from django.conf import settings
from django.db import models
from accounts.models import Room
from accounts.models import Room, StudentProfile


class RepairRequest(models.Model):
    class Category(models.TextChoices):
        PLUMBING = "plumbing", "Сантехника"
        ELECTRICITY = "electricity", "Электрика"
        FURNITURE = "furniture", "Мебель"
        OTHER = "other", "Прочее"

    class Status(models.TextChoices):
        NEW = "new", "Новая"
        IN_PROGRESS = "in_progress", "В работе"
        DONE = "done", "Выполнена"
        REJECTED = "rejected", "Отклонена"

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="repair_requests",
        verbose_name="Заявитель",
    )
    room = models.ForeignKey(
        Room,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Комната",
    )
    category = models.CharField(
        "Категория",
        max_length=20,
        choices=Category.choices,
        default=Category.OTHER,
    )
    description = models.TextField("Описание проблемы")
    status = models.CharField(
        "Статус",
        max_length=20,
        choices=Status.choices,
        default=Status.NEW,
    )
    created_at = models.DateTimeField("Создана", auto_now_add=True)
    updated_at = models.DateTimeField("Обновлена", auto_now=True)

    class Meta:
        verbose_name = "Заявка на ремонт"
        verbose_name_plural = "Заявки на ремонт"
        ordering = ["-created_at"]

    def __str__(self):
        room_str = f"комн. {self.room.number}" if self.room else "без комнаты"
        return f"{self.get_category_display()} ({room_str}) — {self.get_status_display()}"

class LinenRecord(models.Model):
    """Журнал выдачи и сдачи постельного белья (завхоз)."""
    student = models.ForeignKey(
        StudentProfile,
        on_delete=models.CASCADE,
        related_name="linen_records",
        verbose_name="Студент",
    )
    sets_count = models.PositiveSmallIntegerField("Комплектов", default=1)
    issued_date = models.DateField("Дата выдачи", auto_now_add=True)
    is_returned = models.BooleanField("Сдано", default=False)
    returned_date = models.DateField("Дата сдачи", null=True, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Кто выдал",
    )

    class Meta:
        verbose_name = "Запись журнала белья"
        verbose_name_plural = "Журнал белья"
        ordering = ["is_returned", "-issued_date"]

    def __str__(self):
        status = "Сдано" if self.is_returned else "На руках"
        return f"{self.student.user.full_name} ({self.sets_count} компл.) — {status}"