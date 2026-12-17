from django.core.management.base import BaseCommand

from community.services import run_automated_reminders


class Command(BaseCommand):
    help = "Запускает ежедневную проверку и рассылку напоминаний (флюорография, дежурства, оплата)."

    def handle(self, *args, **options):
        res = run_automated_reminders()
        self.stdout.write(
            self.style.SUCCESS(
                f"Отправлено напоминаний: {res['total']} "
                f"(флюорография: {res['fluro']}, дежурства: {res['duty']}, оплата: {res['payment']}, мероприятия: {res['events']})."
            )
        )
