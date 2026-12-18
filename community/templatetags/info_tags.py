import re

from django import template
from django.utils.html import urlize
from django.utils.safestring import mark_safe

register = template.Library()

_BULLET_RE = re.compile(r"^\s*[•\-\*]\s+(.*)$")
_NUMBER_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")


@register.filter
def info_html(value):
    """Превращает текст статьи Инфо в аккуратные абзацы, подзаголовки и списки."""
    if not value:
        return ""

    lines = str(value).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    parts = []
    list_type = None
    list_items = []

    def _link(text):
        return urlize(text, autoescape=True, nofollow=True)

    def flush_list():
        nonlocal list_type, list_items
        if not list_type:
            return
        tag = "ul" if list_type == "ul" else "ol"
        items = "".join(f"<li>{_link(item)}</li>" for item in list_items)
        parts.append(f'<{tag} class="info-list">{items}</{tag}>')
        list_type = None
        list_items = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            flush_list()
            continue

        bullet = _BULLET_RE.match(line)
        if bullet:
            if list_type != "ul":
                flush_list()
                list_type = "ul"
            list_items.append(bullet.group(1))
            continue

        numbered = _NUMBER_RE.match(line)
        if numbered:
            if list_type != "ol":
                flush_list()
                list_type = "ol"
            list_items.append(numbered.group(1))
            continue

        flush_list()
        if line.endswith(":") and len(line) <= 90:
            parts.append(f'<div class="info-subtitle">{_link(line)}</div>')
        else:
            parts.append(f"<p>{_link(line)}</p>")

    flush_list()
    return mark_safe("".join(parts))


@register.filter
def info_icon(title):
    """Подбирает подходящую иконку Bootstrap Icons по заголовку статьи."""
    text = str(title or "").lower()
    if "контакт" in text:
        return "bi-telephone"
    if "мест" in text:
        return "bi-geo-alt"
    if "бесед" in text or "соцсет" in text or "чат" in text:
        return "bi-chat-dots"
    if "документ" in text:
        return "bi-file-earmark-text"
    if "комнат" in text:
        return "bi-door-open"
    if "выдают" in text or "привезти" in text:
        return "bi-box-seam"
    if "первый день" in text or "лайфхак" in text:
        return "bi-lightbulb"
    if "устроен" in text:
        return "bi-building"
    return "bi-journal-text"
