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
