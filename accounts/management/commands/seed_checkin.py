from datetime import date

from django.core.management.base import BaseCommand

from accounts.models import StudentProfile, User

SAMPLE_APPLICANTS = [
    (
        "checkin_1",
        "Галимов",
        "Тимур",
        "Рустемович",
        "M",
        "ИУАИТ",
        "4121-21",
        2,
        "+79171110001",
    ),
    (
        "checkin_2",
        "Сафина",
        "Алина",
        "Маратовна",
        "F",
        "ИХНМ",
        "1121-11",
        1,
        "+79171110002",
    ),
    (
        "checkin_3",
        "Морозов",
        "Даниил",
        "Алексеевич",
        "M",
        "ИУАИТ",
        "4121-21",
        2,
        "+79171110003",
    ),
    (
        "checkin_4",
        "Закирова",
        "Камила",
        "Ильдаровна",
        "F",
        "ИХТИ",
        "2131-12",
        1,
        "+79171110004",
    ),
    (
        "checkin_5",
        "Волков",
        "Артём",
        "Сергеевич",
        "M",
        "ИП",
        "3141-22",
        3,
        "+79171110005",
    ),
    (
        "checkin_6",
        "Николаева",
        "Софья",
        "Дмитриевна",
        "F",
        "ИХНМ",
        "1121-11",
        1,
        "+79171110006",
    ),
]


class Command(BaseCommand):
    help = "Создаёт 6 тестовых заявок на заселение (в статусе На проверке) для демонстрации умного подбора комнат."

    def handle(self, *args, **options):
        created_cnt = 0
        for uname, ln, fn, pat, gender, inst, grp, course, phone in SAMPLE_APPLICANTS:
            if User.objects.filter(username=uname).exists():
                continue
            u = User.objects.create_user(
                username=uname,
                password="password123",
                last_name=ln,
                first_name=fn,
                patronymic=pat,
                phone=phone,
                role=User.Role.STUDENT,
                is_active=False,
            )
            StudentProfile.objects.create(
                user=u,
                gender=gender,
                institute=inst,
                group_number=grp,
                course=course,
                dorm_number=2,
                check_in_date=date.today(),
                med_086_date=date.today(),
                fluorography_date=date.today(),
                has_dermatologist=True,
                approval_status=StudentProfile.ApprovalStatus.PENDING,
            )
            created_cnt += 1

        self.stdout.write(
            self.style.SUCCESS(f"Создано тестовых заявок на заселение: {created_cnt}.")
        )
