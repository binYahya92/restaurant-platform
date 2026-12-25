from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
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
        self.assertNotContains(english, "Chefnod")
        arabic = self.client.get("/ar/")
        self.assertContains(arabic, "<title>اسم ·")
        self.assertContains(arabic, "بخصوص «اسم»")

    def test_english_page_shows_the_cartoon_video(self):
        response = self.client.get("/")
        self.assertContains(response, 'id="watch"', count=1)
        self.assertContains(response, "marketing/cartoon-en.mp4")
        self.assertContains(response, "marketing/cartoon-en-cover.webp")
        self.assertContains(response, 'preload="none"')  # no download until Play is pressed
        self.assertNotContains(response, "See it in 25 seconds")  # not two videos on one page
        for name in ("marketing/cartoon-en.mp4", "marketing/cartoon-en-cover.webp"):
            self.assertIsNotNone(finders.find(name), name)

    def test_arabic_page_keeps_the_animation(self):
        response = self.client.get("/ar/")
        self.assertContains(response, 'id="watch"', count=1)
        self.assertContains(response, 'class="ex-seg"', count=5)  # one bar per scene
        self.assertNotContains(response, "cartoon-en")  # the video is in English only

    def test_explainer_animation_in_arabic(self):
        response = self.client.get("/ar/")
        self.assertContains(response, "شاهده خلال 25 ثانية")
        self.assertContains(response, "يمسح الزبون رمز QR على الطاولة أو الواجهة أو المنشور.")
        self.assertContains(response, "ترنّ شاشة المطبخ، فيضغط الموظف «قبول» ويحدد وقت التجهيز.")
        self.assertContains(response, "حاضر: طلبات الهاتف، بلا هاتف.")
        self.assertContains(response, "جاهز تقريبًا الساعة 12:45 م")
        self.assertNotContains(response, "Place pickup order")  # the drawing is translated too

    @override_settings(BRAND_NAME={"en": "Testname", "ar": "اسم"}, BRAND_MARK="T")
    def test_explainer_uses_business_name_from_settings(self):
        self.assertContains(self.client.get("/ar/"), "اسم: طلبات الهاتف، بلا هاتف.")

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

    def test_same_number_can_ask_only_once(self):
        self.client.post("/", GOOD)
        for typed in ("313 555 0123", "(313) 555-0123", "+1 313.555.0123"):
            cache.clear()  # as if they came back later: the saved request must be enough
            response = self.client.post("/", {**GOOD, "name": "Someone else", "phone": typed})
            self.assertRedirects(response, "/?sent=already#demo", fetch_redirect_response=False)
        self.assertEqual(DemoRequest.objects.get().name, "Sam")  # still only the first one
        page = self.client.get("/?sent=already")
        self.assertContains(page, "We already have a demo request from this number")
        self.assertNotContains(page, "We got your request")

    def test_repeat_message_in_arabic(self):
        self.client.post("/", GOOD)  # asked on the English page, asks again on the Arabic one
        response = self.client.post("/ar/", GOOD)
        self.assertRedirects(response, "/ar/?sent=already#demo", fetch_redirect_response=False)
        self.assertContains(self.client.get("/ar/?sent=already"), "لدينا بالفعل طلب عرض تجريبي من هذا الرقم")

    def test_contacted_number_still_cannot_ask_again(self):
        self.client.post("/", GOOD)
        DemoRequest.objects.update(contacted=True)
        cache.clear()
        self.client.post("/", GOOD)
        self.assertEqual(DemoRequest.objects.count(), 1)

    def test_double_click_saves_one_request(self):
        self.client.post("/", GOOD)
        DemoRequest.objects.all().delete()  # as if the first click isn't saved yet
        response = self.client.post("/", GOOD)
        self.assertRedirects(response, "/?sent=already#demo", fetch_redirect_response=False)
        self.assertFalse(DemoRequest.objects.exists())

    def test_different_number_can_ask(self):
        self.client.post("/", GOOD)
        self.client.post("/", {**GOOD, "phone": "313 555 0199"})
        self.assertEqual(DemoRequest.objects.count(), 2)

    def test_too_many_requests_from_one_address(self):
        for n in range(MAX_DEMO_REQUESTS_PER_ADDRESS):
            self.client.post("/", {**GOOD, "phone": f"313 555 010{n}"})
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
