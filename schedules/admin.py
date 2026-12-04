from django.contrib import admin
from .models import DutyEntry, SanitaryCheck


@admin.register(DutyEntry)
class DutyEntryAdmin(admin.ModelAdmin):
    list_display = ("date", "sector", "room", "is_completed")
    list_filter = ("sector", "is_completed", "date")


@admin.register(SanitaryCheck)
class SanitaryCheckAdmin(admin.ModelAdmin):
    list_display = ("date", "room", "score", "comment", "checked_by")
    list_filter = ("date", "score", "room__sector")
    search_fields = ("room__number", "comment")