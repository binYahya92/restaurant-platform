from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings

from .models import DemoRequest
from .views import MAX_DEMO_REQUESTS_PER_ADDRESS

GOOD = {"name": "Sam", "restaurant_name": "Sam's Grill", "phone": "313 555 0123", "message": "Call after 3"}


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class HomePageTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_english_home_page(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Book a demo")
        self.assertContains(response, 'lang="en" dir="ltr"')
        self.assertContains(response, "/menu/momo/")
        self.assertContains(response, 'href="/login/"')  # staff login in the footer

    def test_arabic_home_page(self):
        response = self.client.get("/ar/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'lang="ar" dir="rtl"')
        self.assertContains(response, "احجز عرضًا تجريبيًا")
        self.assertContains(response, "/ar/menu/momo/")

    @override_settings(BRAND_NAME={"en": "Testname", "ar": "اسم"}, BRAND_MARK="T")
    def test_business_name_comes_from_settings(self):
        english = self.client.get("/")
        self.assertContains(english, "<title>Testname ·")
        self.assertContains(english, "call you about Testname.")
        self.assertNotContains(english, "Hadir")
        arabic = self.client.get("/ar/")
        self.assertContains(arabic, "<title>اسم ·")
        self.assertContains(arabic, "بخصوص «اسم»")

    def test_language_button_points_to_other_language(self):
        self.assertContains(self.client.get("/"), 'name="next" value="/ar/"')
        self.assertContains(self.client.get("/ar/"), 'name="next" value="/"')

    def test_arabic_cookie_sends_visitor_to_arabic_page(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "ar"
        response = self.client.get("/")
        self.assertRedirects(response, "/ar/")

    def test_logged_in_staff_link_goes_to_staff_home(self):
        user = User.objects.create_user("cook", password="x-long-password-1")
        self.client.force_login(user)
        self.assertContains(self.client.get("/"), 'href="/staff/"')

    def test_demo_request_is_saved(self):
        response = self.client.post("/", GOOD)
        self.assertRedirects(response, "/?sent=1#demo", fetch_redirect_response=False)
        demo = DemoRequest.objects.get()
        self.assertEqual(demo.phone, "(313) 555-0123")
        self.assertEqual(demo.restaurant_name, "Sam's Grill")
        self.assertEqual(demo.language, "en")
        self.assertFalse(demo.contacted)
        self.assertContains(self.client.get("/?sent=1"), "We got your request")

    def test_arabic_demo_request_remembers_language(self):
        response = self.client.post("/ar/", GOOD)
        self.assertRedirects(response, "/ar/?sent=1#demo", fetch_redirect_response=False)
        self.assertEqual(DemoRequest.objects.get().language, "ar")

    def test_bad_phone_is_refused(self):
        response = self.client.post("/", {**GOOD, "phone": "12345"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "10-digit US phone number")
        self.assertFalse(DemoRequest.objects.exists())

    def test_name_and_restaurant_are_required(self):
        response = self.client.post("/", {**GOOD, "name": "", "restaurant_name": ""})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(DemoRequest.objects.exists())

    def test_message_is_optional(self):
        self.client.post("/", {**GOOD, "message": ""})
        self.assertEqual(DemoRequest.objects.count(), 1)

    def test_robot_trap_field_is_ignored_quietly(self):
        response = self.client.post("/", {**GOOD, "website": "http://spam.example"})
        self.assertEqual(response.status_code, 302)  # looks like success to the robot
        self.assertFalse(DemoRequest.objects.exists())

    def test_too_many_requests_from_one_address(self):
        for _ in range(MAX_DEMO_REQUESTS_PER_ADDRESS):
            self.client.post("/", GOOD)
        response = self.client.post("/", GOOD)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Too many requests")
        self.assertEqual(DemoRequest.objects.count(), MAX_DEMO_REQUESTS_PER_ADDRESS)


class DemoRequestAdminTests(TestCase):
    def test_superuser_sees_requests_in_admin(self):
        DemoRequest.objects.create(name="Sam", restaurant_name="Sam's Grill", phone="(313) 555-0123")
        admin = User.objects.create_superuser("boss", "", "x-long-password-1")
        self.client.force_login(admin)
        response = self.client.get("/admin/marketing/demorequest/")
        self.assertContains(response, "Sam&#x27;s Grill")
        with self.assertLogs("django.request", "WARNING"):  # Django logs every refused page
            self.assertEqual(self.client.get("/admin/marketing/demorequest/add/").status_code, 403)
