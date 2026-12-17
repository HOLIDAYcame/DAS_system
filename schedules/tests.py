from datetime import date

from django.test import TestCase

from accounts.models import Room, Sector, StudentProfile, User

from .models import DutyEntry, StudentAbsence
from .services import generate_monthly_schedule


class DutyScheduleAlgorithmTests(TestCase):
    def test_algorithm_skips_room_when_all_residents_away(self):
        sector = Sector.objects.create(name="3 этаж (ЛК)")
        r1 = Room.objects.create(number="301", floor=3, sector=sector, capacity=2)
        r2 = Room.objects.create(number="302", floor=3, sector=sector, capacity=2)
        r3 = Room.objects.create(number="303", floor=3, sector=sector, capacity=2)

        u1 = User.objects.create_user(username="st301", password="123")
        p1 = StudentProfile.objects.create(
            user=u1, room=r1, approval_status=StudentProfile.ApprovalStatus.APPROVED
        )
        u2 = User.objects.create_user(username="st302", password="123")
        StudentProfile.objects.create(
            user=u2, room=r2, approval_status=StudentProfile.ApprovalStatus.APPROVED
        )
        u3 = User.objects.create_user(username="st303", password="123")
        StudentProfile.objects.create(
            user=u3, room=r3, approval_status=StudentProfile.ApprovalStatus.APPROVED
        )

        # Единственный жилец 301-й комнаты уехал с 1 по 10 число
        StudentAbsence.objects.create(
            student=p1,
            start_date=date(2027, 1, 1),
            end_date=date(2027, 1, 10),
            reason="Зимние каникулы",
        )

        res = generate_monthly_schedule(sector, 2027, 1)
        self.assertEqual(res["created"], 31)
        self.assertGreaterEqual(res["skipped_away"], 10)

        # Комната 301 не должна стоять в графике с 1 по 10 января
        r1_during_absence = DutyEntry.objects.filter(
            sector=sector, room=r1, date__range=(date(2027, 1, 1), date(2027, 1, 10))
        ).count()
        self.assertEqual(r1_during_absence, 0)
