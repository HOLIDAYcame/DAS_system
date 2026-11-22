from django.contrib import admin
from .models import DutyEntry


@admin.register(DutyEntry)
class DutyEntryAdmin(admin.ModelAdmin):
    list_display = ("date", "sector", "room", "is_completed")
    list_filter = ("sector", "is_completed", "date")