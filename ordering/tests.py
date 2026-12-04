from decimal import Decimal

from django.test import TestCase

from .models import MenuCategory, MenuItem, Order, OrderItem, Restaurant


class RestaurantOrderingFlowTests(TestCase):
    def setUp(self):
        self.restaurant = Restaurant.objects.create(name="Green Bowl", subdomain="green-bowl")
        self.category = MenuCategory.objects.create(restaurant=self.restaurant, name="Mains", sort_order=1)
        self.item = MenuItem.objects.create(
            category=self.category,
            name="Crispy Tofu Bowl",
            description="Tofu, rice, greens, and sauce",
            price=Decimal("14.75"),
        )

    def test_menu_page_loads(self):
        response = self.client.get(f"/menu/{self.restaurant.subdomain}/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.item.name)

    def test_cart_and_checkout_create_order(self):
        add_response = self.client.post(
            f"/menu/{self.restaurant.subdomain}/add/",
            {"item_id": self.item.pk, "quantity": 2},
            follow=True,
        )
        self.assertEqual(add_response.status_code, 200)

        cart_response = self.client.get(f"/menu/{self.restaurant.subdomain}/cart/")
        self.assertEqual(cart_response.status_code, 200)
        self.assertContains(cart_response, self.item.name)

        checkout_response = self.client.post(
            f"/menu/{self.restaurant.subdomain}/checkout/",
            {
                "customer_name": "Ada Lovelace",
                "phone_number": "555-0100",
                "pickup_time": "2026-10-20T18:30:00",
                "customer_notes": "No onions",
            },
            follow=True,
        )

        self.assertEqual(checkout_response.status_code, 200)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)
        order = Order.objects.get(customer_name="Ada Lovelace")
        self.assertEqual(order.total_price, Decimal("29.50"))
        self.assertContains(checkout_response, "Order received")

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Restaurant, StaffProfile


class StaffAccessTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        self.b = Restaurant.objects.create(name="B", subdomain="b")
        self.staff_a = User.objects.create_user("staff_a", password="pw12345!")
        StaffProfile.objects.create(user=self.staff_a, restaurant=self.a)
        self.nobody = User.objects.create_user("nobody", password="pw12345!")
        self.boss = User.objects.create_superuser("boss", password="pw12345!")

    def orders_url(self, sub):
        return reverse("restaurant_orders", kwargs={"subdomain": sub})

    def test_anonymous_is_sent_to_login(self):
        r = self.client.get(self.orders_url("a"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login/", r["Location"])

    def test_staff_can_open_own_restaurant(self):
        self.client.force_login(self.staff_a)
        self.assertEqual(self.client.get(self.orders_url("a")).status_code, 200)

    def test_staff_cannot_open_other_restaurant(self):
        self.client.force_login(self.staff_a)
        self.assertEqual(self.client.get(self.orders_url("b")).status_code, 403)

    def test_user_without_profile_is_blocked(self):
        self.client.force_login(self.nobody)
        self.assertEqual(self.client.get(self.orders_url("a")).status_code, 403)

    def test_superuser_can_open_any(self):
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get(self.orders_url("b")).status_code, 200)

    def test_staff_cannot_change_other_restaurants_status(self):
        self.client.force_login(self.staff_a)
        url = reverse("set_ordering_status", kwargs={"subdomain": "b"})
        r = self.client.post(url, {"ordering_status": "closed"})
        self.assertEqual(r.status_code, 403)
        self.b.refresh_from_db()
        self.assertEqual(self.b.ordering_status, "open")
from django.contrib.auth.models import Group
from django.core.management import call_command

from .models import MenuCategory, MenuItem


class OwnerAdminTests(TestCase):
    def setUp(self):
        call_command("setup_owner_group")
        User = get_user_model()
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        self.b = Restaurant.objects.create(name="B", subdomain="b")
        self.cat_a = MenuCategory.objects.create(restaurant=self.a, name="Mains A")
        self.cat_b = MenuCategory.objects.create(restaurant=self.b, name="Mains B")
        self.item_a = MenuItem.objects.create(category=self.cat_a, name="Dish A", price="5.00")
        self.item_b = MenuItem.objects.create(category=self.cat_b, name="Dish B", price="6.00")
        self.owner = User.objects.create_user("owner_a", password="pw12345!", is_staff=True)
        self.owner.groups.add(Group.objects.get(name="Restaurant owner"))
        StaffProfile.objects.create(user=self.owner, restaurant=self.a)
        self.client.force_login(self.owner)

    def test_item_list_shows_only_own_items(self):
        r = self.client.get(reverse("admin:ordering_menuitem_changelist"))
        self.assertContains(r, "Dish A")
        self.assertNotContains(r, "Dish B")

    def test_cannot_open_another_restaurants_item(self):
        r = self.client.get(reverse("admin:ordering_menuitem_change", args=[self.item_b.pk]))
        self.assertNotEqual(r.status_code, 200)

    def test_cannot_open_another_restaurants_settings(self):
        r = self.client.get(reverse("admin:ordering_restaurant_change", args=[self.b.pk]))
        self.assertNotEqual(r.status_code, 200)

    def test_cannot_add_a_restaurant(self):
        r = self.client.get(reverse("admin:ordering_restaurant_add"))
        self.assertEqual(r.status_code, 403)

    def test_new_category_always_belongs_to_owners_restaurant(self):
        self.client.post(reverse("admin:ordering_menucategory_add"), {
            "name": "Drinks",
            "sort_order": 1,
            "restaurant": self.b.pk,
            "items-TOTAL_FORMS": 0,
            "items-INITIAL_FORMS": 0,
            "items-MIN_NUM_FORMS": 0,
            "items-MAX_NUM_FORMS": 1000,
        })
        self.assertEqual(MenuCategory.objects.get(name="Drinks").restaurant, self.a)

class AvailabilityTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        self.b = Restaurant.objects.create(name="B", subdomain="b")
        cat_a = MenuCategory.objects.create(restaurant=self.a, name="Mains")
        cat_b = MenuCategory.objects.create(restaurant=self.b, name="Mains")
        self.item_a = MenuItem.objects.create(category=cat_a, name="Dish A", price="5.00")
        self.item_b = MenuItem.objects.create(category=cat_b, name="Dish B", price="6.00")
        self.staff = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.staff, restaurant=self.a)

    def set_url(self, sub):
        return reverse("set_item_availability", kwargs={"subdomain": sub})

    def test_anonymous_cannot_change_availability(self):
        r = self.client.post(self.set_url("a"), {"item_id": self.item_a.pk, "available": "0"})
        self.assertEqual(r.status_code, 302)
        self.item_a.refresh_from_db()
        self.assertTrue(self.item_a.available)

    def test_staff_can_mark_own_item_sold_out_and_back(self):
        self.client.force_login(self.staff)
        self.client.post(self.set_url("a"), {"item_id": self.item_a.pk, "available": "0"})
        self.item_a.refresh_from_db()
        self.assertFalse(self.item_a.available)
        self.client.post(self.set_url("a"), {"item_id": self.item_a.pk, "available": "1"})
        self.item_a.refresh_from_db()
        self.assertTrue(self.item_a.available)

    def test_staff_cannot_change_another_restaurants_item(self):
        self.client.force_login(self.staff)
        r = self.client.post(self.set_url("a"), {"item_id": self.item_b.pk, "available": "0"})
        self.assertEqual(r.status_code, 404)
        self.item_b.refresh_from_db()
        self.assertTrue(self.item_b.available)

    def test_staff_cannot_open_another_restaurants_page(self):
        self.client.force_login(self.staff)
        r = self.client.get(reverse("menu_availability", kwargs={"subdomain": "b"}))
        self.assertEqual(r.status_code, 403)

    def test_sold_out_item_disappears_from_customer_menu(self):
        self.client.force_login(self.staff)
        self.client.post(self.set_url("a"), {"item_id": self.item_a.pk, "available": "0"})
        self.client.logout()
        r = self.client.get(reverse("menu", kwargs={"subdomain": "a"}))
        self.assertNotContains(r, "Dish A")

from decimal import Decimal

from .models import Order
from .views import add_tax


class TaxTests(TestCase):
    def setUp(self):
        self.r = Restaurant.objects.create(name="T", subdomain="t", tax_rate=Decimal("6"))
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains")
        self.item = MenuItem.objects.create(category=cat, name="Dish", price=Decimal("10.99"))

    def test_tax_rounds_to_the_cent(self):
        tax, total = add_tax(self.r, Decimal("10.99"))
        self.assertEqual(tax, Decimal("0.66"))
        self.assertEqual(total, Decimal("11.65"))

    def test_zero_rate_adds_no_tax(self):
        self.r.tax_rate = Decimal("0")
        tax, total = add_tax(self.r, Decimal("10.99"))
        self.assertEqual(tax, Decimal("0.00"))
        self.assertEqual(total, Decimal("10.99"))

    def test_checkout_saves_tax_on_the_order(self):
        self.client.post(reverse("cart_set", kwargs={"subdomain": "t"}),
                         {"item_id": self.item.pk, "quantity": 1})
        self.client.post(reverse("checkout", kwargs={"subdomain": "t"}),
                         {"customer_name": "Sam", "phone_number": "3135550100"})
        order = Order.objects.get()
        self.assertEqual(order.subtotal, Decimal("10.99"))
        self.assertEqual(order.tax_amount, Decimal("0.66"))
        self.assertEqual(order.total_price, Decimal("11.65"))
        self.assertEqual(order.tax_rate, Decimal("6"))

from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from . import menu_import
from .models import MenuImport


class ImportParsingTests(SimpleTestCase):
    def test_price_formats(self):
        cases = {
            "12.99": "12.99", "$12.99": "12.99", "12,99": "12.99", "1,299.50": "1299.50",
            "1.299,50": "1299.50", "١٢٫٥": "12.50", "9": "9.00", " 7 ": "7.00",
        }
        for text, want in cases.items():
            self.assertEqual(menu_import.parse_price(text), Decimal(want), text)

    def test_bad_prices(self):
        for text in ["", "abc", "-5", "12-15", "1.2.3", None]:
            self.assertIsNone(menu_import.parse_price(text), text)

    def test_csv_with_arabic_and_carried_category(self):
        data = "\ufeffcategory,name,description,price\nمقبلات,حمص,,5.5\n,Falafel,,4\n".encode("utf-8")
        rows = menu_import.read_rows(data, "menu.csv")
        self.assertEqual(rows[0]["name"], "حمص")
        self.assertEqual(rows[1]["category"], "مقبلات")

    def test_xlsx_file(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(["category", "name", "description", "price"])
        ws.append(["Mains", "Pizza (Small)", "", 9])
        buf = BytesIO()
        wb.save(buf)
        rows = menu_import.read_rows(buf.getvalue(), "menu.xlsx")
        self.assertEqual(rows[0]["name"], "Pizza (Small)")

    def test_bad_files_are_refused(self):
        for data, name in [(b"", "a.csv"), (b"a,b\n1,2\n", "a.csv"), (b"x", "a.txt")]:
            with self.assertRaises(menu_import.ImportFileError):
                menu_import.read_rows(data, name)

    def test_validation_flags_problems(self):
        rows = [
            {"category": "A", "name": "X", "description": "", "price": "5", "available": True},
            {"category": "a", "name": "x", "description": "", "price": "abc", "available": True},
            {"category": "", "name": "", "description": "", "price": "500", "available": True},
        ]
        results = menu_import.validate_rows(rows)
        self.assertEqual(results[0]["errors"], [])
        self.assertTrue(results[1]["errors"])
        self.assertTrue(results[2]["errors"])


class ImportFlowTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        self.b = Restaurant.objects.create(name="B", subdomain="b")
        self.owner = User.objects.create_user("owner_a", password="pw12345!", is_staff=True)
        StaffProfile.objects.create(user=self.owner, restaurant=self.a)
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)
        self.other_owner = User.objects.create_user("owner_b", password="pw12345!", is_staff=True)
        StaffProfile.objects.create(user=self.other_owner, restaurant=self.b)

    def upload_url(self, sub="a"):
        return reverse("import_upload", kwargs={"subdomain": sub})

    def test_anonymous_is_sent_to_login(self):
        self.assertEqual(self.client.get(self.upload_url()).status_code, 302)

    def test_kitchen_staff_cannot_import(self):
        self.client.force_login(self.kitchen)
        self.assertEqual(self.client.get(self.upload_url()).status_code, 403)

    def test_other_restaurants_owner_cannot_import(self):
        self.client.force_login(self.other_owner)
        self.assertEqual(self.client.get(self.upload_url("a")).status_code, 403)

    def test_upload_review_and_confirm(self):
        self.client.force_login(self.owner)
        f = SimpleUploadedFile("menu.csv", b"category,name,description,price\nMains,Soup,,4.5\n", content_type="text/csv")
        r = self.client.post(self.upload_url(), {"file": f})
        self.assertEqual(r.status_code, 302)
        draft = MenuImport.objects.get()
        url = reverse("import_review", kwargs={"subdomain": "a", "pk": draft.pk})
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {
            "count": "1", "category_0": "Mains", "name_0": "Soup", "description_0": "",
            "price_0": "4.50", "available_0": "on", "action": "confirm",
        })
        item = MenuItem.objects.get(name="Soup")
        self.assertEqual(item.price, Decimal("4.50"))
        self.assertEqual(item.category.restaurant, self.a)
        draft.refresh_from_db()
        self.assertEqual(draft.status, "applied")

    def test_errors_block_confirm(self):
        self.client.force_login(self.owner)
        draft = MenuImport.objects.create(restaurant=self.a, filename="x.csv", rows=[])
        url = reverse("import_review", kwargs={"subdomain": "a", "pk": draft.pk})
        self.client.post(url, {
            "count": "1", "category_0": "Mains", "name_0": "Soup", "price_0": "abc",
            "available_0": "on", "action": "confirm",
        })
        self.assertFalse(MenuItem.objects.exists())
        draft.refresh_from_db()
        self.assertEqual(draft.status, "draft")

    def test_other_restaurants_draft_is_not_reachable(self):
        draft = MenuImport.objects.create(restaurant=self.b, filename="x.csv", rows=[])
        self.client.force_login(self.owner)
        url = reverse("import_review", kwargs={"subdomain": "a", "pk": draft.pk})
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_update_keeps_items_and_nothing_is_deleted(self):
        cat = MenuCategory.objects.create(restaurant=self.a, name="Mains")
        keep = MenuItem.objects.create(category=cat, name="Old dish", price="3.00")
        soup = MenuItem.objects.create(category=cat, name="Soup", price="4.00")
        rows = [{"category": "mains", "name": "soup", "description": "New", "price": "$5.25", "available": True}]
        stats = menu_import.apply_rows(self.a, rows, mark_missing=True)
        soup.refresh_from_db()
        keep.refresh_from_db()
        self.assertEqual(soup.price, Decimal("5.25"))
        self.assertEqual(soup.description, "New")
        self.assertTrue(MenuItem.objects.filter(pk=keep.pk).exists())
        self.assertFalse(keep.available)
        self.assertEqual(MenuCategory.objects.filter(restaurant=self.a).count(), 1)
        self.assertEqual(stats["updated"], 1)
import tempfile

from django.test import override_settings
from PIL import Image


def png_upload(name="dish.png"):
    buf = BytesIO()
    Image.new("RGB", (60, 40), "red").save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


class DishPhotoTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(MEDIA_ROOT=tmp.name)
        override.enable()
        self.addCleanup(override.disable)

        User = get_user_model()
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        self.b = Restaurant.objects.create(name="B", subdomain="b")
        self.owner = User.objects.create_user("owner_a", password="pw12345!", is_staff=True)
        StaffProfile.objects.create(user=self.owner, restaurant=self.a)
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)
        self.item = MenuItem.objects.create(
            category=MenuCategory.objects.create(restaurant=self.a, name="Mains"),
            name="Soup", price="4.00",
        )
        self.other_item = MenuItem.objects.create(
            category=MenuCategory.objects.create(restaurant=self.b, name="Mains"),
            name="Stew", price="6.00",
        )

    def page(self, sub="a"):
        return reverse("dish_photos", kwargs={"subdomain": sub})

    def setter(self, pk, sub="a"):
        return reverse("dish_photo_set", kwargs={"subdomain": sub, "pk": pk})

    def test_anonymous_goes_to_login(self):
        self.assertEqual(self.client.get(self.page()).status_code, 302)

    def test_kitchen_staff_cannot_open_it(self):
        self.client.force_login(self.kitchen)
        self.assertEqual(self.client.get(self.page()).status_code, 403)
        self.assertEqual(self.client.post(self.setter(self.item.pk), {"photo": png_upload()}).status_code, 403)

    def test_owner_sees_items(self):
        self.client.force_login(self.owner)
        r = self.client.get(self.page())
        self.assertContains(r, "Soup")
        self.assertNotContains(r, "Stew")

    def test_upload_sets_photo(self):
        self.client.force_login(self.owner)
        self.client.post(self.setter(self.item.pk), {"photo": png_upload()})
        self.item.refresh_from_db()
        self.assertTrue(self.item.photo)

    def test_non_image_is_refused(self):
        self.client.force_login(self.owner)
        bad = SimpleUploadedFile("dish.png", b"not an image", content_type="image/png")
        self.client.post(self.setter(self.item.pk), {"photo": bad})
        self.item.refresh_from_db()
        self.assertFalse(self.item.photo)

    def test_other_restaurants_item_is_not_reachable(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.setter(self.other_item.pk, "a"), {"photo": png_upload()})
        self.assertEqual(r.status_code, 404)
        self.other_item.refresh_from_db()
        self.assertFalse(self.other_item.photo)

    def test_remove_clears_photo(self):
        self.client.force_login(self.owner)
        self.client.post(self.setter(self.item.pk), {"photo": png_upload()})
        self.client.post(self.setter(self.item.pk), {"remove": "1"})
        self.item.refresh_from_db()
        self.assertFalse(self.item.photo)

    def test_only_missing_filter(self):
        self.client.force_login(self.owner)
        salad = MenuItem.objects.create(category=self.item.category, name="Salad", price="5.00")
        self.client.post(self.setter(self.item.pk), {"photo": png_upload()})
        r = self.client.get(self.page() + "?missing=1")
        self.assertContains(r, f'id="item-{salad.pk}"')
        self.assertNotContains(r, f'id="item-{self.item.pk}"')