from django.contrib import admin

from .models import LinenRecord, RepairRequest


@admin.register(RepairRequest)
class RepairRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "category", "room", "author", "status", "created_at")
    list_filter = ("status", "category", "created_at")
    search_fields = ("description", "room__number", "author__last_name")


@admin.register(LinenRecord)
class LinenRecordAdmin(admin.ModelAdmin):
    list_display = (
        "student",
        "sets_count",
        "issued_date",
        "is_returned",
        "returned_date",
    )
    list_filter = ("is_returned", "issued_date")
