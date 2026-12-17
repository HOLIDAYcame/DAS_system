from django.conf import settings
from django.db import models

from accounts.models import Room, Sector, StudentProfile


class DutyEntry(models.Model):
    sector = models.ForeignKey(
        Sector,
        on_delete=models.CASCADE,
        related_name="duty_entries",
        verbose_name="Участок",
    )
    room = models.ForeignKey(
        Room,
        on_delete=models.CASCADE,
        related_name="duty_entries",
        verbose_name="Дежурная комната",
    )
    date = models.DateField("Дата дежурства")
    is_completed = models.BooleanField("Выполнено", default=False)
    notes = models.CharField("Примечание", max_length=255, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Кто обновил",
    )

    class Meta:
        verbose_name = "Запись дежурства"
        verbose_name_plural = "График дежурств"
        ordering = ["date"]
        unique_together = ("sector", "date")

    def __str__(self):
        return f"{self.date} — {self.sector.name}: комн. {self.room.number}"


class SanitaryCheck(models.Model):
    """Журнал обходов сансектора (оценка чистоты комнат от 1 до 5)."""

    room = models.ForeignKey(
        Room,
        on_delete=models.CASCADE,
        related_name="sanitary_checks",
        verbose_name="Комната",
    )
    date = models.DateField("Дата обхода")
    score = models.PositiveSmallIntegerField("Оценка (1–5)", default=5)
    comment = models.CharField("Замечание", max_length=255, blank=True)
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Кто проверял",
    )

    class Meta:
        verbose_name = "Оценка чистоты комнаты"
        verbose_name_plural = "Журнал обходов сансектора"
        ordering = ["-date", "room__number"]
        unique_together = ("room", "date")

    def __str__(self):
        return f"{self.date} — комн. {self.room.number}: {self.score}/5"


class StudentAbsence(models.Model):
    """Запись об отъезде студента (учитывается алгоритмом генерации дежурств)."""

    student = models.ForeignKey(
        StudentProfile,
        on_delete=models.CASCADE,
        related_name="absences",
        verbose_name="Студент",
    )
    start_date = models.DateField("Дата отъезда")
    end_date = models.DateField("Дата возвращения")
    reason = models.CharField(
        "Причина", max_length=150, blank=True, default="Отъезд домой"
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)

    class Meta:
        verbose_name = "Отъезд студента"
        verbose_name_plural = "Отъезды студентов"
        ordering = ["-start_date"]

    def __str__(self):
        return f"{self.student.user.full_name}: {self.start_date:%d.%m.%Y} – {self.end_date:%d.%m.%Y}"
