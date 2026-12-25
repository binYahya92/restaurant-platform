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


class OwnerPagesArabicTests(TestCase):
    """Step 2: the owner's Menu, dish, category, options and Settings pages."""

    def setUp(self):
        User = get_user_model()
        self.r = Restaurant.objects.create(name="Lang Bowl", subdomain="lang-bowl", arabic_enabled=True)
        self.cat = MenuCategory.objects.create(restaurant=self.r, name="Mains")
        self.item = MenuItem.objects.create(category=self.cat, name="Rice bowl", price="9.50")
        self.owner = User.objects.create_user("boss", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.r, role="owner", language="ar")
        self.client.force_login(self.owner)

    def url(self, name, **kw):
        return reverse(name, kwargs={"subdomain": "lang-bowl", **kw})

    def test_menu_page(self):
        r = self.client.get(self.url("menu_availability"))
        self.assertContains(r, 'dir="rtl"')
        self.assertContains(r, "إضافة طبق")
        self.assertContains(r, "متوفر")
        self.assertContains(r, "Rice bowl")  # dish names stay as the owner typed them

    def test_dish_form_labels_and_errors(self):
        r = self.client.post(self.url("dish_edit", pk=self.item.pk),
                             {"name": "Rice bowl", "category": self.cat.pk, "price": "-1", "available": "on"})
        self.assertContains(r, "حفظ التغييرات", status_code=400 if r.status_code == 400 else 200)
        self.assertContains(r, "لا يمكن أن يكون السعر أقل من صفر.", status_code=r.status_code)
        self.assertContains(r, "السعر", status_code=r.status_code)

    def test_category_and_options_pages(self):
        self.assertContains(self.client.get(self.url("category_add")), "قسم جديد")
        self.assertContains(self.client.get(self.url("option_groups")), "إضافة مجموعة خيارات")
        self.assertContains(self.client.get(self.url("option_group_add")), "السؤال")

    def test_settings_page(self):
        r = self.client.get(self.url("restaurant_settings"))
        self.assertContains(r, "ساعات العمل")
        self.assertContains(r, "الاثنين")  # weekday names from Django's own Arabic
        self.assertContains(r, "حفظ الإعدادات")

    def test_saved_message_in_arabic(self):
        r = self.client.post(self.url("category_add"), {"name": "Drinks"}, follow=True)
        self.assertContains(r, "تم حفظ Drinks.")


class StaffAndImportPagesArabicTests(TestCase):
    """Step 3: Staff logins, Log out all devices, Import menu and Dish photos."""

    def setUp(self):
        User = get_user_model()
        self.r = Restaurant.objects.create(name="Lang Bowl", subdomain="lang-bowl")
        self.owner = User.objects.create_user("boss", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.r, role="owner", language="ar")
        self.client.force_login(self.owner)

    def url(self, name, **kw):
        return reverse(name, kwargs={"subdomain": "lang-bowl", **kw})

    def test_pages(self):
        self.assertContains(self.client.get(self.url("staff_page")), "إضافة حساب لموظف مطبخ")
        self.assertContains(self.client.get(self.url("staff_page")), "مالك")  # role name
        self.assertContains(self.client.get(self.url("log_out_devices")), "تسجيل الخروج من كل الأجهزة")
        self.assertContains(self.client.get(self.url("import_upload")), "جهّز ملفك")
        self.assertContains(self.client.get(self.url("dish_photos")), "صور الأطباق")

    def test_add_staff_errors_in_arabic(self):
        r = self.client.post(self.url("staff_page"), {"first_name": "Sam", "username": "sam lee",
                                                      "password1": "x", "password2": "y"})
        self.assertContains(r, "بدون مسافات", status_code=400)

    def test_import_error_in_arabic(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        f = SimpleUploadedFile("menu.csv", b"", content_type="text/csv")
        r = self.client.post(self.url("import_upload"), {"file": f})
        self.assertContains(r, "الملف فارغ.", status_code=r.status_code)
