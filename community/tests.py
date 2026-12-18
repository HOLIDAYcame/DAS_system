from datetime import date

from django.test import TestCase
from django.urls import reverse

from accounts.models import Room, Sector, StudentProfile, User

from .models import (
    ElectionBallot,
    ElectionCandidate,
    ElectionConference,
    ElectionPoll,
    ElectionVoter,
    Notification,
)


class OvkVotingTests(TestCase):
    def setUp(self):
        self.sector = Sector.objects.create(name="1 этаж")
        self.room = Room.objects.create(
            number="101", floor=1, sector=self.sector, capacity=3
        )
        self.student = User.objects.create_user(
            username="voter1",
            password="password123",
            role=User.Role.STUDENT,
        )
        StudentProfile.objects.create(
            user=self.student,
            room=self.room,
            approval_status=StudentProfile.ApprovalStatus.APPROVED,
        )
        self.conf = ElectionConference.objects.create(
            title="ОВК 2026",
            date=date.today(),
            total_delegates=30,
            present_delegates=20,
            is_visible=True,
            is_voting_open=True,
        )
        self.poll = ElectionPoll.objects.create(
            conference=self.conf,
            title="Выборы старосты 1 этажа",
            sector=self.sector,
        )
        self.cand1 = ElectionCandidate.objects.create(poll=self.poll, name="Кандидат 1")
        self.cand2 = ElectionCandidate.objects.create(poll=self.poll, name="Кандидат 2")

    def test_quorum_two_thirds_calculation(self):
        """Кворум 2/3 от 30 делегатов = 20 человек."""
        self.assertEqual(self.conf.quorum_required, 20)
        self.assertTrue(self.conf.has_quorum)
        self.conf.present_delegates = 19
        self.assertFalse(self.conf.has_quorum)

    def test_anonymous_vote_and_no_double_voting(self):
        """Студент может проголосовать ровно 1 раз; повторный голос игнорируется."""
        self.client.force_login(self.student)
        url = reverse("ovk_hub")

        # Первое голосование
        self.client.post(url, {"poll_id": self.poll.id, "candidate_id": self.cand1.id})
        self.assertEqual(
            ElectionVoter.objects.filter(poll=self.poll, user=self.student).count(), 1
        )
        self.assertEqual(ElectionBallot.objects.filter(poll=self.poll).count(), 1)

        # Попытка проголосовать второй раз
        self.client.post(url, {"poll_id": self.poll.id, "candidate_id": self.cand2.id})
        self.assertEqual(
            ElectionVoter.objects.filter(poll=self.poll, user=self.student).count(), 1
        )
        self.assertEqual(ElectionBallot.objects.filter(poll=self.poll).count(), 1)


class NotificationBroadcastTests(TestCase):
    def setUp(self):
        self.commandant = User.objects.create_user(
            username="commandant1",
            password="password123",
            role=User.Role.COMMANDANT,
            last_name="Петров",
            first_name="Пётр",
        )
        self.student = User.objects.create_user(
            username="student1",
            password="password123",
            role=User.Role.STUDENT,
            last_name="Иванов",
            first_name="Иван",
        )
        self.room = Room.objects.create(number="218", floor=2, capacity=3)
        StudentProfile.objects.create(
            user=self.student,
            room=self.room,
            group_number="ИУАИТ-1",
            approval_status=StudentProfile.ApprovalStatus.APPROVED,
        )
        self.watchman = User.objects.create_user(
            username="watchman1",
            password="password123",
            role=User.Role.WATCHMAN,
            last_name="Сидоров",
            first_name="Сидор",
        )

    def test_messages_hub_has_recipient_search_markup(self):
        self.client.force_login(self.commandant)
        response = self.client.get(reverse("messages_hub"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('id="broadcastUserSearch"', html)
        self.assertIn('placeholder="Поиск: ФИО, роль, комната, группа..."', html)
        self.assertIn('id="broadcastUserSelect"', html)

        student_option = html.split(f'value="{self.student.id}"', 1)[1].split("</option>", 1)[0]
        self.assertIn("иванов иван", student_option)
        self.assertIn("студент", student_option)
        self.assertIn("комн. 218", student_option)
        self.assertIn("группа иуаит-1", student_option)
        self.assertIn("комната 218", student_option)

        watchman_option = html.split(f'value="{self.watchman.id}"', 1)[1].split("</option>", 1)[0]
        self.assertIn("сидоров сидор", watchman_option)
        self.assertIn("вахтёр", watchman_option)

    def test_broadcast_to_concrete_user(self):
        self.client.force_login(self.commandant)
        response = self.client.post(
            reverse("messages_hub"),
            {
                "action": "broadcast",
                "target": "user",
                "user_id": self.student.id,
                "category": Notification.Category.INFO,
                "title": "Тест",
                "message": "Текст уведомления",
            },
        )
        self.assertRedirects(response, reverse("messages_hub"))
        notification = Notification.objects.get(recipient=self.student)
        self.assertEqual(notification.sender, self.commandant)
        self.assertEqual(notification.title, "Тест")
        self.assertEqual(notification.message, "Текст уведомления")

    def test_broadcast_to_user_requires_selected_recipient(self):
        self.client.force_login(self.commandant)
        response = self.client.post(
            reverse("messages_hub"),
            {
                "action": "broadcast",
                "target": "user",
                "user_id": "",
                "category": Notification.Category.INFO,
                "title": "Тест",
                "message": "Текст",
            },
        )
        self.assertRedirects(response, reverse("messages_hub"))
        self.assertEqual(Notification.objects.count(), 0)


class OvkManageLayoutTests(TestCase):
    def setUp(self):
        self.chairman = User.objects.create_user(
            username="ovk_chairman",
            password="password123",
            role=User.Role.CHAIRMAN,
        )
        self.conf = ElectionConference.objects.create(
            title="ОВК 2026",
            date=date.today(),
            total_delegates=30,
            present_delegates=20,
            is_visible=True,
            is_voting_open=True,
        )
        self.poll = ElectionPoll.objects.create(
            conference=self.conf,
            title="Выборы старосты 1 этажа",
        )
        self.candidate = ElectionCandidate.objects.create(
            poll=self.poll,
            name="Иванов Иван",
        )
        ElectionBallot.objects.create(poll=self.poll, candidate=self.candidate)

    def test_manage_page_has_compact_sections_and_keeps_all_actions(self):
        self.client.force_login(self.chairman)
        response = self.client.get(
            reverse("ovk_manage_detail", args=[self.conf.id])
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        for action in [
            "create_conference",
            "update_conference",
            "toggle_visible",
            "toggle_voting",
            "toggle_results",
            "add_poll",
            "delete_poll",
            "add_candidate",
            "delete_candidate",
            "appoint_winner",
        ]:
            self.assertIn(f'value="{action}"', html)

        for marker in [
            'id="createOvkModal"',
            'id="ovkSettings"',
            'id="addPollBox"',
            'id="polls"',
            f'id="pollBody{self.poll.id}"',
            "filterSelectOptions",
        ]:
            self.assertIn(marker, html)
        self.assertIn('data-bs-target="#ovkSettings"', html)
        self.assertIn('data-bs-target="#addPollBox"', html)

    def test_add_candidate_redirects_back_to_poll_section(self):
        self.client.force_login(self.chairman)
        url = reverse("ovk_manage_detail", args=[self.conf.id])
        response = self.client.post(
            url,
            {
                "action": "add_candidate",
                "poll_id": self.poll.id,
                "cand_name": "Новый кандидат",
                "cand_desc": "комн. 101",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response["Location"], f"{url}#pollBody{self.poll.id}"
        )
        self.assertTrue(
            ElectionCandidate.objects.filter(
                poll=self.poll, name="Новый кандидат"
            ).exists()
        )
