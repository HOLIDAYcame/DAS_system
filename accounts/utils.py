import os
from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image, ImageOps

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def compress_uploaded_image(field_file, max_side=1280, quality=82):
    """Сжимает свежезагруженное изображение через Pillow (PDF и уже сохранённые файлы пропускает)."""
    if not field_file or getattr(field_file, "_committed", True):
        return

    ext = os.path.splitext(field_file.name)[1].lower()
    if ext not in IMAGE_EXTENSIONS:
        return

    try:
        field_file.seek(0)
        img = Image.open(field_file)
        img = ImageOps.exif_transpose(img)

        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            bg.paste(img, mask=img.split()[-1] if img.mode in ("RGBA", "LA") else None)
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")

        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)

        buf = BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        base_name = os.path.splitext(os.path.basename(field_file.name))[0]
        field_file.save(f"{base_name}.jpg", ContentFile(buf.getvalue()), save=False)
    except Exception:
        # Если файл повреждён или нестандартный — сохраняем как есть
        return

def log_audit(request, category, action, details="", notify_vk=None):
    """Записывает действие в журнал аудита; в ВК дублирует только критичные события."""
    from .models import AuditLog, User

    actor = getattr(request, "user", None)
    if actor and not actor.is_authenticated:
        actor = None

    ip = None
    if request:
        xff = request.META.get("HTTP_X_FORWARDED_FOR")
        ip = xff.split(",")[0].strip() if xff else request.META.get("REMOTE_ADDR")

    AuditLog.objects.create(
        actor=actor,
        category=category,
        action=action[:200],
        details=details,
        ip_address=ip,
    )

    if notify_vk is None:
        # По умолчанию в ВК шлём смену ролей, выселение и удаление/восстановление актов (но не обычное создание)
        critical_cats = {AuditLog.Category.ROLE, AuditLog.Category.EVICTION}
        is_act_critical = category == AuditLog.Category.ACT and any(
            word in action.lower() for word in ("удал", "корзин", "восстанов")
        )
        notify_vk = (category in critical_cats) or is_act_critical

    if notify_vk:
        from community.gateway import send_external_notification

        who = actor.full_name if actor else "Система"
        leaders = (
            User.objects.filter(
                is_active=True,
                notify_audit_alerts=True,
                vk_id__isnull=False,
                role__in=[User.Role.CHAIRMAN, User.Role.COMMANDANT],
            )
            | User.objects.filter(
                is_active=True,
                is_superuser=True,
                notify_audit_alerts=True,
                vk_id__isnull=False,
            )
        )
        for leader in leaders.distinct():
            send_external_notification(
                leader,
                f"Аудит: {action}",
                f"Выполнил: {who}\nПодробности: {details or '—'}",
                category="warning",
                force=True,
            )