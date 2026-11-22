from django.conf import settings
from django.db import models
from accounts.models import Room, Sector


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