from django.contrib import admin

from .models import DutyEntry, SanitaryCheck, StudentAbsence


@admin.register(DutyEntry)
class DutyEntryAdmin(admin.ModelAdmin):
    list_display = ("date", "sector", "room", "is_completed")
    list_filter = ("sector", "is_completed", "date")


@admin.register(SanitaryCheck)
class SanitaryCheckAdmin(admin.ModelAdmin):
    list_display = ("date", "room", "score", "comment", "checked_by")
    list_filter = ("date", "score", "room__sector")
    search_fields = ("room__number", "comment")


@admin.register(StudentAbsence)
class StudentAbsenceAdmin(admin.ModelAdmin):
    list_display = ("student", "start_date", "end_date", "reason", "created_at")
    list_filter = ("start_date", "end_date")
    search_fields = ("student__user__last_name", "student__room__number", "reason")
