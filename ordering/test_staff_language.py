"""Kitchen and owner pages in each staff member's own language (see ordering/staff_language.py)."""
from datetime import time as clock_time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import MenuCategory, MenuItem, Order, OrderEvent, Restaurant, StaffProfile
from .staff_language import COOKIE_NAME


class StaffLanguageTests(TestCase):
    def setUp(self):
        User = get_user_model()
        # Open 24 hours, so ASAP orders and slots exist whatever time the tests run.
        self.r = Restaurant.objects.create(name="Lang Bowl", subdomain="lang-bowl",
                                           opens_at=clock_time(0, 0), closes_at=clock_time(0, 0))
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains")
        self.item = MenuItem.objects.create(category=cat, name="Rice bowl", price="9.50")
        self.cook = User.objects.create_user("cook", password="pw12345!", first_name="Sam")
        self.cook_profile = StaffProfile.objects.create(user=self.cook, restaurant=self.r)
        self.maria = User.objects.create_user("maria", password="pw12345!")
        StaffProfile.objects.create(user=self.maria, restaurant=self.r)
        self.boss = User.objects.create_superuser("boss", password="pw12345!")
        self.order = Order.objects.create(restaurant=self.r, customer_name="Ada", phone_number="(313) 555-0000")
        self.orders_url = reverse("restaurant_orders", kwargs={"subdomain": "lang-bowl"})

    def switch(self, language, next_url=None):
        return self.client.post(reverse("set_staff_language"),
                                {"language": language, "next": next_url or self.orders_url})

    # ----- default and switching -----
    def test_kitchen_screen_is_english_by_default(self):
        self.client.force_login(self.cook)
        r = self.client.get(self.orders_url)
        self.assertContains(r, 'lang="en" dir="ltr"')
        self.assertContains(r, "Taking orders:")
        self.assertContains(r, ">العربية</button>")  # the button to switch

    def test_switch_saves_for_this_login_and_goes_back(self):
        self.client.force_login(self.cook)
        r = self.switch("ar")
        self.assertRedirects(r, self.orders_url, fetch_redirect_response=False)
        self.cook_profile.refresh_from_db()
        self.assertEqual(self.cook_profile.language, "ar")
        self.assertEqual(r.cookies[COOKIE_NAME].value, "ar")
        page = self.client.get(self.orders_url)
        self.assertContains(page, 'lang="ar" dir="rtl"')
        self.assertContains(page, "استقبال الطلبات:")
        self.assertContains(page, "طلب جديد واحد ينتظر")  # the new order alarm banner
        self.assertContains(page, ">English</button>")

    def test_language_follows_the_login_not_the_tablet(self):
        StaffProfile.objects.filter(user=self.cook).update(language="ar")
        self.client.force_login(self.cook)
        self.assertContains(self.client.get(self.orders_url), 'dir="rtl"')
        self.client.logout()
        # Maria logs in on the same browser: her own choice (English) wins over the cookie.
        self.client.cookies[COOKIE_NAME] = "ar"
        self.client.force_login(self.maria)
        self.assertContains(self.client.get(self.orders_url), 'dir="ltr"')

    def test_switch_back_to_english(self):
        StaffProfile.objects.filter(user=self.cook).update(language="ar")
        self.client.force_login(self.cook)
        self.switch("en")
        self.assertContains(self.client.get(self.orders_url), "Taking orders:")

    def test_superuser_choice_kept_in_session(self):
        self.client.force_login(self.boss)
        self.switch("ar")
        self.assertContains(self.client.get(self.orders_url), 'dir="rtl"')

    def test_unknown_language_changes_nothing(self):
        self.client.force_login(self.cook)
        self.switch("xx")
        self.cook_profile.refresh_from_db()
        self.assertEqual(self.cook_profile.language, "en")

    def test_switch_refuses_other_websites(self):
        self.client.force_login(self.cook)
        r = self.switch("ar", next_url="https://evil.example.com/")
        self.assertEqual(r["Location"], reverse("staff_home"))

    # ----- login page -----
    def test_login_page_follows_the_browser_choice(self):
        self.assertContains(self.client.get(reverse("login")), "Staff login")
        self.switch("ar", next_url=reverse("login"))  # not logged in: only the cookie
        r = self.client.get(reverse("login"))
        self.assertContains(r, 'dir="rtl"')
        self.assertContains(r, "تسجيل الدخول")

    # ----- other staff pages -----
    def test_partial_history_and_pickup_time_pages_in_arabic(self):
        StaffProfile.objects.filter(user=self.cook).update(language="ar")
        self.client.force_login(self.cook)
        partial = self.client.get(reverse("orders_partial", kwargs={"subdomain": "lang-bowl"}))
        self.assertContains(partial, "قبول · جاهز خلال:")
        self.assertContains(partial, "15 دقيقة")
        history = self.client.get(reverse("order_history", kwargs={"subdomain": "lang-bowl"}))
        self.assertContains(history, "سجل الطلبات")
        change = self.client.get(reverse("change_pickup_time", kwargs={"subdomain": "lang-bowl", "order_id": self.order.pk}))
        self.assertContains(change, "تغيير وقت الاستلام")

    def test_open_paused_closed_note_in_arabic(self):
        StaffProfile.objects.filter(user=self.cook).update(language="ar")
        self.client.force_login(self.cook)
        r = self.client.post(reverse("set_ordering_status", kwargs={"subdomain": "lang-bowl"}),
                             {"ordering_status": "paused"})
        self.assertIn("مفتوح", r.json()["note"])

    def test_saved_history_line_stays_english(self):
        StaffProfile.objects.filter(user=self.cook).update(language="ar")
        self.client.force_login(self.cook)
        self.client.post(reverse("update_order_status", kwargs={"subdomain": "lang-bowl", "order_id": self.order.pk}),
                         {"status": "confirmed", "wait_minutes": 30})
        event = OrderEvent.objects.get(order=self.order)
        self.assertEqual(event.detail, "ready in 30 min")
        # ...but the action name on the card is shown in Arabic.
        page = self.client.get(self.orders_url)
        self.assertContains(page, "تم القبول بواسطة")

    # ----- customer pages are not affected -----
    def test_customer_menu_stays_english_for_arabic_staff(self):
        StaffProfile.objects.filter(user=self.cook).update(language="ar")
        self.client.force_login(self.cook)
        r = self.client.get(reverse("menu", kwargs={"subdomain": "lang-bowl"}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'lang="en"')

    def test_next_request_starts_from_english(self):
        StaffProfile.objects.filter(user=self.cook).update(language="ar")
        self.client.force_login(self.cook)
        self.client.get(self.orders_url)
        self.client.logout()
        self.assertContains(self.client.get(reverse("login")), "Staff login")
