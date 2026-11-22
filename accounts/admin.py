from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import Room, Sector, StudentProfile, User, ViolationAct


class ViolationActInline(admin.TabularInline):
    model = ViolationAct
    extra = 0


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ("username", "full_name", "role", "phone", "telegram_id")
    list_filter = ("role", "is_active")
    search_fields = ("username", "first_name", "last_name", "patronymic", "phone")
    fieldsets = UserAdmin.fieldsets + (
        ("Дополнительно", {"fields": ("patronymic", "role", "phone", "telegram_id")}),
    )


@admin.register(Sector)
class SectorAdmin(admin.ModelAdmin):
    list_display = ("name", "elder")
    search_fields = ("name",)


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ("number", "floor", "sector", "capacity")
    list_filter = ("floor", "sector")
    search_fields = ("number",)


@admin.register(StudentProfile)
class StudentProfileAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "room",
        "institute",
        "group_number",
        "course",
        "funding_type",
        "payment_amount",
        "is_evicted",
    )
    list_filter = ("is_evicted", "funding_type", "course", "room__sector", "has_dermatologist")
    search_fields = (
        "user__last_name",
        "user__first_name",
        "room__number",
        "group_number",
        "contract_number",
    )
    inlines = [ViolationActInline]


@admin.register(ViolationAct)
class ViolationActAdmin(admin.ModelAdmin):
    list_display = ("date", "student", "reason", "issued_by")
    list_filter = ("date",)
    search_fields = ("student__user__last_name", "reason")