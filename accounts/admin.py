from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.utils.safestring import mark_safe

from .models import (
    AuditLog,
    DormSettings,
    FireAlarmZone,
    GuestVisit,
    ProfileChangeRequest,
    Room,
    RoomTransferRequest,
    Sector,
    StudentProfile,
    User,
    ViolationAct,
    WatchmanShift,
)


@admin.register(ProfileChangeRequest)
class ProfileChangeRequestAdmin(admin.ModelAdmin):
    list_display = ("student", "field_name", "status", "created_at", "reviewed_by")
    list_filter = ("status", "field_name", "created_at")


@admin.register(RoomTransferRequest)
class RoomTransferRequestAdmin(admin.ModelAdmin):
    list_display = (
        "student",
        "from_room",
        "desired_room",
        "assigned_room",
        "status",
        "created_at",
    )
    list_filter = ("status", "created_at")


@admin.register(GuestVisit)
class GuestVisitAdmin(admin.ModelAdmin):
    list_display = (
        "visit_date",
        "guest_name",
        "host",
        "status",
        "arrived_at",
        "left_at",
    )
    list_filter = ("status", "visit_date")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor", "category", "action", "ip_address")
    list_filter = ("category", "created_at")
    search_fields = ("action", "details", "actor__last_name", "actor__username")
    readonly_fields = (
        "actor",
        "category",
        "action",
        "details",
        "ip_address",
        "created_at",
    )

    def has_add_permission(self, request):
        return False


class DormSettingsForm(forms.ModelForm):
    class Meta:
        model = DormSettings
        fields = "__all__"
        widgets = {
            "primary_color": forms.TextInput(
                attrs={
                    "type": "color",
                    "style": "width: 60px; height: 35px; padding: 2px;",
                }
            ),
            "navbar_color": forms.TextInput(
                attrs={
                    "type": "color",
                    "style": "width: 60px; height: 35px; padding: 2px;",
                }
            ),
        }


class ViolationActInline(admin.TabularInline):
    model = ViolationAct
    extra = 0


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ("username", "full_name", "role", "phone", "telegram_id", "vk_id")
    list_filter = ("role", "is_active")
    search_fields = ("username", "first_name", "last_name", "patronymic", "phone")
    fieldsets = UserAdmin.fieldsets + (
        (
            "Дополнительно",
            {
                "fields": (
                    "patronymic",
                    "role",
                    "phone",
                    "telegram_id",
                    "vk_id",
                    "notify_vk_enabled",
                    "notify_audit_alerts",
                )
            },
        ),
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
    list_filter = (
        "is_evicted",
        "funding_type",
        "course",
        "room__sector",
        "has_dermatologist",
    )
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


@admin.register(DormSettings)
class DormSettingsAdmin(admin.ModelAdmin):
    form = DormSettingsForm
    list_display = ("dorm_name", "university_name", "primary_color", "navbar_color")
    readonly_fields = ("color_presets",)

    @admin.display(description="Быстрые пресеты (КНИТУ)")
    def color_presets(self, obj):
        presets = [
            ("ДАС № 2 (Рубиновый)", "ДАС № 2", "#e11d48", "#161922"),
            ("ДАС № 1 (Синий)", "ДАС № 1", "#2563eb", "#0f172a"),
            ("ДАС № 3 (Изумрудный)", "ДАС № 3", "#059669", "#111827"),
            ("КНИТУ Индиго", "ДАС № 2", "#6366f1", "#151823"),
        ]
        buttons = []
        for label, name, primary, nav in presets:
            buttons.append(
                f'<button type="button" style="margin:2px 4px 2px 0;padding:4px 10px;'
                f'border-radius:6px;border:1px solid {primary};background:{primary};color:#fff;cursor:pointer;" '
                f"onclick=\"document.getElementById('id_dorm_name').value='{name}';"
                f"document.getElementById('id_primary_color').value='{primary}';"
                f"document.getElementById('id_navbar_color').value='{nav}';\">"
                f"{label}</button>"
            )
        return mark_safe("<div>" + "".join(buttons) + "</div>")

    def has_add_permission(self, request):
        return not DormSettings.objects.exists()


@admin.register(FireAlarmZone)
class FireAlarmZoneAdmin(admin.ModelAdmin):
    list_display = ("zone_code", "location", "floor", "sensor_type")
    list_filter = ("floor", "sensor_type")
    search_fields = ("zone_code", "location", "notes")


@admin.register(WatchmanShift)
class WatchmanShiftAdmin(admin.ModelAdmin):
    list_display = ("date", "watchman_name", "shift_type", "notes")
    list_filter = ("shift_type", "date")
    search_fields = ("watchman_name",)
