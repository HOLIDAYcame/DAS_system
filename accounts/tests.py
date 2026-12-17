from datetime import date

from django.test import TestCase
from django.urls import reverse

from .models import Room, Sector, StudentProfile, User, ViolationAct
from .services import recommend_rooms_for_student


class AccountsCoreTests(TestCase):
    def setUp(self):
        self.sector = Sector.objects.create(name="2 этаж (ЛК)")
        self.room_boys = Room.objects.create(
            number="201", floor=2, sector=self.sector, capacity=3
        )
        self.room_girls = Room.objects.create(
            number="202", floor=2, sector=self.sector, capacity=2
        )
        self.room_full = Room.objects.create(
            number="203", floor=2, sector=self.sector, capacity=1
        )

        # Обычный студент
        self.student_user = User.objects.create_user(
            username="ivanov",
            email="ivanov@test.ru",
            password="password123",
            last_name="Иванов",
            first_name="Иван",
            patronymic="Иванович",
            role=User.Role.STUDENT,
        )
        self.student_profile = StudentProfile.objects.create(
            user=self.student_user,
            room=self.room_boys,
            institute="ИУАИТ",
            group_number="4121-21",
            course=2,
            fluorography_date=date(2026, 5, 10),
        )

        # Студентка в комнате 202
        self.girl_user = User.objects.create_user(
            username="petrova",
            password="password123",
            last_name="Петрова",
            first_name="Анна",
            patronymic="Сергеевна",
            role=User.Role.STUDENT,
        )
        StudentProfile.objects.create(
            user=self.girl_user,
            room=self.room_girls,
            institute="ИХНМ",
            group_number="1111-11",
            course=1,
        )

        # Занятая 1-местная комната 203
        self.full_user = User.objects.create_user(
            username="sidorov",
            password="password123",
            last_name="Сидоров",
            first_name="Пётр",
            patronymic="Петрович",
            role=User.Role.STUDENT,
        )
        StudentProfile.objects.create(user=self.full_user, room=self.room_full)

        # Комендант
        self.commandant = User.objects.create_user(
            username="komendant",
            password="password123",
            role=User.Role.COMMANDANT,
        )

    def test_fluorography_auto_expiry_plus_one_year(self):
        """Дата окончания флюорографии автоматически считается как +1 год."""
        self.student_profile.refresh_from_db()
        self.assertEqual(self.student_profile.fluorography_until, date(2027, 5, 10))

    def test_login_by_email_or_username(self):
        """Пользователь может войти и по логину, и по Email."""
        self.assertTrue(self.client.login(username="ivanov", password="password123"))
        self.client.logout()
        self.assertTrue(
            self.client.login(username="ivanov@test.ru", password="password123")
        )

    def test_rbac_blocks_student_from_staff_sections(self):
        """Обычный студент получает 403 на закрытых разделах (База, Аттестация, Шахматка)."""
        self.client.force_login(self.student_user)
        for url_name in (
            "student_database",
            "rooms_chessboard",
            "rating_view",
            "charts_dashboard",
        ):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(
                resp.status_code, 403, f"Студент не должен иметь доступ к {url_name}"
            )

    def test_rbac_allows_commandant(self):
        """Комендант имеет доступ к Базе, Шахматке и Аналитике."""
        self.client.force_login(self.commandant)
        for url_name in (
            "student_database",
            "rooms_chessboard",
            "rating_view",
            "charts_dashboard",
        ):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(
                resp.status_code, 200, f"Комендант должен иметь доступ к {url_name}"
            )

    def test_direct_media_student_docs_blocked_152fz(self):
        """Прямой доступ к /media/student_docs/ заблокирован по 152-ФЗ."""
        self.client.force_login(self.student_user)
        resp = self.client.get("/media/student_docs/passport/test.jpg")
        self.assertEqual(resp.status_code, 403)

    def test_smart_room_recommendation(self):
        """Алгоритм подбора комнаты учитывает пол, группу/институт и пропускает полные комнаты."""
        new_user = User.objects.create_user(
            username="new_boy",
            password="password123",
            last_name="Смирнов",
            first_name="Алексей",
            patronymic="Дмитриевич",
            role=User.Role.STUDENT,
        )
        new_profile = StudentProfile.objects.create(
            user=new_user,
            institute="ИУАИТ",
            group_number="4121-21",
            course=2,
            approval_status=StudentProfile.ApprovalStatus.PENDING,
        )
        recs = recommend_rooms_for_student(new_profile, top_n=3)
        rec_numbers = [r["room"].number for r in recs]
        self.assertIn("201", rec_numbers)
        self.assertEqual(
            rec_numbers[0], "201"
        )  # Одногруппник и тот же институт — на 1 месте
        self.assertNotIn("202", rec_numbers)  # Женская комната исключена
        self.assertNotIn("203", rec_numbers)  # Полная комната исключена


class WatchmanAndSoftDeleteActTests(TestCase):
    def setUp(self):
        self.sector = Sector.objects.create(name="2 этаж (ЛК)")
        self.room = Room.objects.create(
            number="205", floor=2, sector=self.sector, capacity=2
        )
        self.student_user = User.objects.create_user(
            username="st_act", password="123", role=User.Role.STUDENT
        )
        self.profile = StudentProfile.objects.create(
            user=self.student_user,
            room=self.room,
            approval_status=StudentProfile.ApprovalStatus.APPROVED,
        )
        self.watchman = User.objects.create_user(
            username="watch1", password="123", role=User.Role.WATCHMAN
        )
        self.chairman = User.objects.create_user(
            username="chair1", password="123", role=User.Role.CHAIRMAN
        )

    def test_watchman_isolated_from_council_and_db(self):
        self.client.force_login(self.watchman)
        # При заходе на главную перекидывает на Пост вахты
        resp_home = self.client.get("/")
        self.assertEqual(resp_home.status_code, 302)
        self.assertIn("/watchman/", resp_home["Location"])
        # Пост вахты доступен, а база и акты — закрыты
        self.assertEqual(self.client.get("/watchman/").status_code, 200)
        self.assertEqual(self.client.get("/students/").status_code, 403)
        self.assertEqual(self.client.get("/acts/").status_code, 403)

    def test_soft_deleted_act_excluded_from_rating_and_restorable(self):
        from analytics.services import calculate_activity_rating

        act = ViolationAct.objects.create(
            student=self.profile, reason="Шум", issued_by=self.chairman
        )
        _, stats = calculate_activity_rating()
        self.assertEqual(stats["total_acts"], 1)

        # Мягко удаляем акт через view
        self.client.force_login(self.chairman)
        self.client.post("/acts/", {"action": "delete", "act_id": act.id})
        act.refresh_from_db()
        self.assertTrue(act.is_deleted)

        _rows, stats = calculate_activity_rating()
        self.assertEqual(stats["total_acts"], 0)

        # Восстанавливаем акт из корзины
        self.client.post("/acts/", {"action": "restore", "act_id": act.id})
        act.refresh_from_db()
        self.assertFalse(act.is_deleted)
