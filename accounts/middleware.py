from django.shortcuts import render


class PrettyForbiddenMiddleware:
    """Перехватывает обычные ответы 403 и рендерит красивую страницу ошибки."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith("/media/student_docs/"):
            return render(
                request,
                "403.html",
                {
                    "reason": "Прямой доступ к персональным документам закрыт. Открывайте файлы через систему."
                },
                status=403,
            )
        response = self.get_response(request)
        content_type = response.get("Content-Type", "")
        if (
            response.status_code == 403
            and "application/json" not in content_type
            and not request.path.startswith("/admin/")
        ):
            reason = response.content.decode("utf-8", errors="ignore").strip()
            if not reason or "<html" in reason.lower():
                reason = "У вашей роли недостаточно прав для просмотра этого раздела."
            return render(request, "403.html", {"reason": reason}, status=403)
        return response
