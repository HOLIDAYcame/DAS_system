from django.test import TestCase
from django.urls import reverse

from accounts.models import Room, User

from .models import RepairRequest


class RepairListFilterTests(TestCase):
    def setUp(self):
        self.room = Room.objects.create(number="301", floor=3)
        self.student = User.objects.create_user(
            username="repair_student", password="password123", role=User.Role.STUDENT
        )
        self.other_student = User.objects.create_user(
            username="repair_other", password="password123", role=User.Role.STUDENT
        )
        self.manager = User.objects.create_user(
            username="repair_manager", password="password123", role=User.Role.MANAGER
        )
        self.req_new = RepairRequest.objects.create(
            author=self.student,
            room=self.room,
            description="Новая заявка",
            status=RepairRequest.Status.NEW,
        )
        self.req_progress = RepairRequest.objects.create(
            author=self.student,
            room=self.room,
            description="В работе",
            status=RepairRequest.Status.IN_PROGRESS,
        )
        self.req_rejected = RepairRequest.objects.create(
            author=self.other_student,
            room=self.room,
            description="Отклонённая",
            status=RepairRequest.Status.REJECTED,
        )

    def test_manager_sees_all_requests_and_filter_tabs(self):
        self.client.force_login(self.manager)
        resp = self.client.get(reverse("repair_list"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertContains(resp, "Новая заявка")
        self.assertContains(resp, "В работе")
        self.assertContains(resp, "Отклонённая")
        self.assertEqual(resp.context["status_tabs"][0]["count"], 3)
        self.assertIn('aria-label="Фильтр заявок по статусу"', html)

    def test_manager_can_filter_by_status(self):
        self.client.force_login(self.manager)
        resp = self.client.get(reverse("repair_list"), {"status": "rejected"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            [r.id for r in resp.context["requests"]], [self.req_rejected.id]
        )
        self.assertContains(resp, "Отклонённая")
        self.assertEqual(resp.context["status_filter"], "rejected")

    def test_manager_can_sort_oldest_first(self):
        self.client.force_login(self.manager)
        resp = self.client.get(reverse("repair_list"), {"sort": "oldest"})
        ids = [r.id for r in resp.context["requests"]]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(resp.context["sort_by"], "oldest")

    def test_invalid_filter_falls_back_to_all(self):
        self.client.force_login(self.manager)
        resp = self.client.get(reverse("repair_list"), {"status": "unknown"})
        self.assertEqual(resp.context["status_filter"], "all")
        self.assertEqual(len(resp.context["requests"]), 3)

    def test_student_sees_only_own_requests(self):
        self.client.force_login(self.student)
        resp = self.client.get(reverse("repair_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Новая заявка")
        self.assertNotContains(resp, "Отклонённая")
        self.assertNotContains(resp, 'aria-label="Фильтр заявок по статусу"')

    def test_status_update_keeps_filter_in_redirect(self):
        self.client.force_login(self.manager)
        url = reverse("repair_list") + "?status=new&sort=oldest"
        resp = self.client.post(
            url,
            {
                "action": "update_status",
                "request_id": self.req_new.id,
                "status": RepairRequest.Status.DONE,
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], url)
        self.req_new.refresh_from_db()
        self.assertEqual(self.req_new.status, RepairRequest.Status.DONE)
