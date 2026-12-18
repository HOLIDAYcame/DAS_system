import re
import shutil
import tempfile
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import (
    ProfileChangeRequest,
    Room,
    Sector,
    StudentProfile,
    User,
    ViolationAct,
)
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

    def test_pending_registration_card_has_collapsible_room_recommendations(self):
        applicant_user = User.objects.create_user(
            username="pending_rec",
            password="password123",
            last_name="Новиков",
            first_name="Иван",
            role=User.Role.STUDENT,
            is_active=False,
        )
        applicant = StudentProfile.objects.create(
            user=applicant_user,
            institute="ИУАИТ",
            group_number="4121-21",
            course=2,
            approval_status=StudentProfile.ApprovalStatus.PENDING,
        )
        self.client.force_login(self.commandant)
        resp = self.client.get(reverse("pending_registrations"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('class="pending-card mb-4"', html)
        self.assertIn(f'data-bs-target="#recs_{applicant.id}"', html)
        self.assertIn("pending-rec-toggle collapsed", html)
        self.assertIn("pending-rec-card", html)
        self.assertIn('name="room_id"', html)


class AdmissionDocumentAccessTests(TestCase):
    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media_root)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.addCleanup(shutil.rmtree, self.media_root, True)

        self.applicant = User.objects.create_user(
            username="applicant_doc",
            password="password123",
            role=User.Role.STUDENT,
            is_active=False,
        )
        self.profile = StudentProfile.objects.create(
            user=self.applicant,
            doc_passport=SimpleUploadedFile(
                "passport.jpg", b"fake-jpeg", content_type="image/jpeg"
            ),
            photo=SimpleUploadedFile(
                "photo.jpg", b"fake-jpeg", content_type="image/jpeg"
            ),
            approval_status=StudentProfile.ApprovalStatus.PENDING,
        )
        self.elder = User.objects.create_user(
            username="elder_doc", password="password123", role=User.Role.ELDER
        )
        self.watchman = User.objects.create_user(
            username="watchman_doc", password="password123", role=User.Role.WATCHMAN
        )
        self.other_student = User.objects.create_user(
            username="student_doc", password="password123", role=User.Role.STUDENT
        )

    def test_registration_reviewer_can_view_attached_documents(self):
        """Студсовет (в т.ч. староста) видит сканы в заявке на заселение."""
        self.client.force_login(self.elder)
        resp = self.client.get(
            reverse("student_document_view", args=[self.profile.id, "doc_passport"])
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "image/jpeg")
        resp.close()

    def test_owner_can_view_own_documents(self):
        self.applicant.is_active = True
        self.applicant.save(update_fields=["is_active"])
        self.client.force_login(self.applicant)
        resp = self.client.get(
            reverse("student_document_view", args=[self.profile.id, "doc_passport"])
        )
        self.assertEqual(resp.status_code, 200)
        resp.close()

    def test_other_student_cannot_view_foreign_documents(self):
        self.client.force_login(self.other_student)
        resp = self.client.get(
            reverse("student_document_view", args=[self.profile.id, "doc_passport"])
        )
        self.assertEqual(resp.status_code, 403)

    def test_watchman_can_view_pass_photo_but_not_passport(self):
        """Вахтёру нужно фото для пропуска, но не сканы паспорта."""
        self.client.force_login(self.watchman)
        photo_resp = self.client.get(
            reverse("student_document_view", args=[self.profile.id, "photo"])
        )
        self.assertEqual(photo_resp.status_code, 200)
        photo_resp.close()

        passport_resp = self.client.get(
            reverse("student_document_view", args=[self.profile.id, "doc_passport"])
        )
        self.assertEqual(passport_resp.status_code, 403)

    def test_watchman_cannot_open_admission_requests(self):
        self.client.force_login(self.watchman)
        self.assertEqual(self.client.get(reverse("pending_registrations")).status_code, 403)

    def test_pending_page_has_search_and_document_links(self):
        self.client.force_login(self.elder)
        resp = self.client.get(reverse("pending_registrations"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('name="q"', html)
        self.assertIn(
            reverse("student_document_view", args=[self.profile.id, "doc_passport"]),
            html,
        )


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

    def test_act_form_has_student_search(self):
        self.client.force_login(self.chairman)
        resp = self.client.get("/acts/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('id="actStudentSearch"', html)
        self.assertIn('id="actStudentSelect"', html)
        self.assertIn('placeholder="Поиск: ФИО, комната, группа..."', html)
        option = html.split(f'value="{self.profile.id}"', 1)[1].split("</option>", 1)[0]
        self.assertIn("st_act", option)
        self.assertIn("комн. 205", option)

    def test_create_act_from_form(self):
        self.client.force_login(self.chairman)
        resp = self.client.post(
            "/acts/",
            {
                "action": "create",
                "student_id": self.profile.id,
                "reason": "Шум",
                "description": "После 22:00",
            },
        )
        self.assertRedirects(resp, "/acts/")
        self.assertTrue(
            ViolationAct.objects.filter(student=self.profile, reason="Шум").exists()
        )

    def test_eviction_toggles_work_via_ajax_without_reload(self):
        self.profile.eviction_in_progress = True
        self.profile.save(update_fields=["eviction_in_progress"])
        self.client.force_login(self.chairman)

        page = self.client.get(reverse("eviction_hub"))
        html = page.content.decode()
        self.assertIn("eviction-card", html)
        self.assertIn("js-evict-step-form", html)
        self.assertIn("eviction-finalize-hint", html)
        self.assertIn('data-action="toggle_linen"', html)
        self.assertIn('data-action="toggle_room"', html)
        self.assertIn('<input type="hidden" name="action" value="toggle_linen">', html)
        self.assertIn('<input type="hidden" name="action" value="toggle_room">', html)
        self.assertIn('form.getAttribute("action")', html)
        self.assertNotIn("fetch(form.action", html)

        linen_resp = self.client.post(
            reverse("eviction_hub"),
            {"action": "toggle_linen", "profile_id": self.profile.id},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(linen_resp.status_code, 200)
        self.assertEqual(linen_resp["Content-Type"], "application/json")
        linen_data = linen_resp.json()
        self.assertTrue(linen_data["ok"])
        self.assertTrue(linen_data["linen_returned"])
        self.assertFalse(linen_data["room_inspected"])
        self.assertFalse(linen_data["ready"])
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.linen_returned)

        room_resp = self.client.post(
            reverse("eviction_hub"),
            {"action": "toggle_room", "profile_id": self.profile.id},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(room_resp.status_code, 200)
        room_data = room_resp.json()
        self.assertTrue(room_data["room_inspected"])
        self.assertEqual(room_data["room_inspected_by"], self.chairman.full_name)
        self.assertTrue(room_data["ready"])
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.room_inspected)
        self.assertEqual(self.profile.room_inspected_by, self.chairman)

        undo_resp = self.client.post(
            reverse("eviction_hub"),
            {"action": "toggle_room", "profile_id": self.profile.id},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        undo_data = undo_resp.json()
        self.assertFalse(undo_data["room_inspected"])
        self.assertEqual(undo_data["room_inspected_by"], "")
        self.assertFalse(undo_data["ready"])

    def test_eviction_toggle_without_ajax_falls_back_to_redirect(self):
        self.profile.eviction_in_progress = True
        self.profile.save(update_fields=["eviction_in_progress"])
        self.client.force_login(self.chairman)
        resp = self.client.post(
            reverse("eviction_hub"),
            {"action": "toggle_linen", "profile_id": self.profile.id},
        )
        self.assertRedirects(resp, reverse("eviction_hub"))
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.linen_returned)

    def test_eviction_toggle_ajax_passes_csrf_with_form_token(self):
        self.profile.eviction_in_progress = True
        self.profile.save(update_fields=["eviction_in_progress"])
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.chairman)
        url = reverse("eviction_hub")
        page = client.get(url, HTTP_HOST="localhost")
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        form_match = re.search(
            r'<form method="post" class="js-evict-step-form.*?</form>', html, re.DOTALL
        )
        self.assertIsNotNone(form_match)
        token_match = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"', form_match.group(0)
        )
        self.assertIsNotNone(token_match)

        resp = client.post(
            url,
            {
                "csrfmiddlewaretoken": token_match.group(1),
                "profile_id": str(self.profile.id),
                "action": "toggle_room",
            },
            HTTP_HOST="localhost",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/json")
        self.assertTrue(resp.json()["room_inspected"])
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.room_inspected)

    def test_eviction_ajax_unknown_action_returns_json_error(self):
        self.profile.eviction_in_progress = True
        self.profile.save(update_fields=["eviction_in_progress"])
        self.client.force_login(self.chairman)
        resp = self.client.post(
            reverse("eviction_hub"),
            {"profile_id": self.profile.id},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp["Content-Type"], "application/json")
        self.assertFalse(resp.json()["ok"])


class ProfileChangeModerationNotificationTests(TestCase):
    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media_root)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.addCleanup(shutil.rmtree, self.media_root, True)

        self.student_user = User.objects.create_user(
            username="mod_student",
            password="password123",
            last_name="Иванов",
            first_name="Иван",
            role=User.Role.STUDENT,
        )
        self.profile = StudentProfile.objects.create(
            user=self.student_user,
            group_number="4121-21",
            course=2,
        )
        self.commandant = User.objects.create_user(
            username="mod_commandant",
            password="password123",
            role=User.Role.COMMANDANT,
        )
        self.chairman = User.objects.create_user(
            username="mod_chairman",
            password="password123",
            role=User.Role.CHAIRMAN,
        )
        self.secretary = User.objects.create_user(
            username="mod_secretary",
            password="password123",
            role=User.Role.SECRETARY,
        )
        self.superuser = User.objects.create_superuser(
            username="mod_root",
            email="mod_root@example.com",
            password="password123",
        )
        self.manager = User.objects.create_user(
            username="mod_manager",
            password="password123",
            role=User.Role.MANAGER,
        )

    def test_photo_upload_notifies_moderators_and_nav_shows_badge(self):
        from community.models import Notification

        self.client.force_login(self.student_user)
        resp = self.client.post(
            reverse("user_profile"),
            {
                "action": "update_contact",
                "phone": "+7 999 123-45-67",
                "email": "student@example.com",
                "photo": SimpleUploadedFile(
                    "new_photo.jpg", b"fake-jpeg", content_type="image/jpeg"
                ),
            },
        )
        self.assertRedirects(
            resp, reverse("user_profile"), fetch_redirect_response=False
        )
        change_req = ProfileChangeRequest.objects.get(
            student=self.profile,
            field_name=ProfileChangeRequest.FieldChoice.PHOTO,
        )
        self.assertEqual(change_req.status, ProfileChangeRequest.Status.PENDING)

        notifications = Notification.objects.filter(
            title__startswith="Заявка на смену документа:"
        )
        expected = {
            self.commandant.id,
            self.chairman.id,
            self.secretary.id,
            self.superuser.id,
        }
        self.assertEqual(
            set(notifications.values_list("recipient_id", flat=True)), expected
        )
        self.assertFalse(
            notifications.filter(recipient=self.manager).exists(),
        )
        self.assertTrue(
            all(n.sender_id == self.student_user.id for n in notifications)
        )

        self.client.force_login(self.chairman)
        page = self.client.get(reverse("profile_changes_moderation"))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["pending_moderation_count"], 1)
        html = page.content.decode()
        self.assertIn("1 на проверке", html)
        self.assertIn("Модерация фото и доков", html)
        self.assertIn(
            f'href="{reverse("profile_changes_moderation")}"',
            html,
        )

        resp = self.client.post(
            reverse("profile_changes_moderation"),
            {
                "action": "approve",
                "req_id": change_req.id,
                "decision_comment": "Фото подходит",
            },
        )
        self.assertRedirects(resp, reverse("profile_changes_moderation"))
        change_req.refresh_from_db()
        self.assertEqual(change_req.status, ProfileChangeRequest.Status.APPROVED)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.student_user,
                title="Обновление одобрено: Фото 3×4",
            ).exists()
        )

    def test_document_request_notifies_moderators_and_reject_notifies_student(self):
        from community.models import Notification

        self.client.force_login(self.student_user)
        resp = self.client.post(
            reverse("user_profile"),
            {
                "action": "request_doc_change",
                "field_name": ProfileChangeRequest.FieldChoice.FLUOROGRAPHY,
                "new_file": SimpleUploadedFile(
                    "fluro.pdf", b"%PDF-1.4 test", content_type="application/pdf"
                ),
                "new_date": "2026-12-01",
                "comment": "Новая флюорография",
            },
        )
        self.assertRedirects(
            resp, reverse("user_profile"), fetch_redirect_response=False
        )
        change_req = ProfileChangeRequest.objects.get(
            student=self.profile,
            field_name=ProfileChangeRequest.FieldChoice.FLUOROGRAPHY,
        )
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.chairman,
                title="Заявка на смену документа: Флюорография",
            ).exists()
        )

        self.client.force_login(self.commandant)
        resp = self.client.post(
            reverse("profile_changes_moderation"),
            {
                "action": "reject",
                "req_id": change_req.id,
                "decision_comment": "Файл нечитаемый",
            },
        )
        self.assertRedirects(resp, reverse("profile_changes_moderation"))
        change_req.refresh_from_db()
        self.assertEqual(change_req.status, ProfileChangeRequest.Status.REJECTED)
        student_note = Notification.objects.get(
            recipient=self.student_user,
            title="Обновление отклонено: Флюорография",
        )
        self.assertEqual(student_note.category, Notification.Category.WARNING)
        self.assertIn("Файл нечитаемый", student_note.message)
