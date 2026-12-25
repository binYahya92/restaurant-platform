from datetime import time, timedelta
from decimal import Decimal

from unittest import mock

from django.test import TestCase
from django.utils import timezone
from django.utils.formats import date_format

from .models import MenuCategory, MenuItem, Order, OrderItem, Restaurant


def week_data(opens="11:00", closes="21:00"):
    """The seven opening-hours rows the Settings page sends, all with the same hours."""
    data = {}
    for d in range(7):
        data[f"day{d}-opens_at"] = opens
        data[f"day{d}-closes_at"] = closes
    return data


class RestaurantOrderingFlowTests(TestCase):
    def setUp(self):
        # Open 24 hours, so "as soon as possible" works whatever time the tests run.
        self.restaurant = Restaurant.objects.create(
            name="Green Bowl", subdomain="green-bowl", opens_at=time(0, 0), closes_at=time(0, 0)
        )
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
                "phone_number": "313-555-0100",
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
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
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
        # Open 24 hours, so "as soon as possible" works whatever time the tests run.
        self.r = Restaurant.objects.create(
            name="T", subdomain="t", tax_rate=Decimal("6"), opens_at=time(0, 0), closes_at=time(0, 0)
        )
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
        self.owner = User.objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)
        self.other_owner = User.objects.create_user("owner_b", password="pw12345!")
        StaffProfile.objects.create(user=self.other_owner, restaurant=self.b, role="owner")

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
        self.owner = User.objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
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

from . import views as order_views


class CancelOrderTests(TestCase):
    def setUp(self):
        self.a = Restaurant.objects.create(name="A", subdomain="a", phone="(313) 555-0123")
        self.b = Restaurant.objects.create(name="B", subdomain="b")
        self.order = Order.objects.create(restaurant=self.a, customer_name="Sam", phone_number="3135550000")
        self.token = order_views.make_order_token(self.order)
        User = get_user_model()
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)

    def cancel_url(self, sub="a", token=None):
        return reverse("cancel_order", kwargs={"subdomain": sub, "token": token or self.token})

    def status_url(self):
        return reverse("order_status", kwargs={"subdomain": "a", "token": self.token})

    def set_status(self, status):
        Order.objects.filter(pk=self.order.pk).update(status=status)

    def kitchen_post(self, **data):
        self.client.force_login(self.kitchen)
        url = reverse("update_order_status", kwargs={"subdomain": "a", "order_id": self.order.pk})
        return self.client.post(url, data)

    def test_customer_can_cancel_a_pending_order(self):
        r = self.client.post(self.cancel_url())
        self.assertRedirects(r, self.status_url())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")
        self.assertEqual(self.order.rejection_reason, Order.CANCELLED_BY_CUSTOMER)
        self.assertContains(self.client.get(self.status_url()), "Order cancelled")

    def test_too_late_once_the_kitchen_accepted(self):
        self.set_status("confirmed")
        r = self.client.post(self.cancel_url(), follow=True)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "confirmed")
        self.assertContains(r, "too late to cancel")

    def test_double_cancel_is_harmless(self):
        self.client.post(self.cancel_url())
        r = self.client.post(self.cancel_url(), follow=True)
        self.assertNotContains(r, "too late to cancel")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")

    def test_cancel_needs_post(self):
        self.assertEqual(self.client.get(self.cancel_url()).status_code, 405)

    def test_bad_token_is_refused(self):
        self.assertEqual(self.client.post(self.cancel_url(token="nonsense")).status_code, 404)

    def test_token_does_not_work_for_another_restaurant(self):
        self.assertEqual(self.client.post(self.cancel_url(sub="b")).status_code, 404)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "pending")

    def test_kitchen_cannot_revive_a_cancelled_order(self):
        self.client.post(self.cancel_url())
        self.kitchen_post(status="confirmed")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")
        self.assertEqual(self.order.rejection_reason, Order.CANCELLED_BY_CUSTOMER)

    def test_kitchen_accept_and_reject_still_work(self):
        self.kitchen_post(status="confirmed", wait_minutes="30")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "confirmed")
        self.kitchen_post(status="cancelled", rejection_reason="Out of chicken")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")
        self.assertEqual(self.order.rejection_reason, "Out of chicken")

    def test_reject_still_needs_a_reason(self):
        self.kitchen_post(status="cancelled")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "pending")

    def test_status_page_shows_the_right_box(self):
        r = self.client.get(self.status_url())
        self.assertContains(r, "Cancel my order")
        self.assertContains(r, '<div class="panel call" id="call-box" hidden>')
        self.set_status("confirmed")
        r = self.client.get(self.status_url())
        self.assertNotContains(r, "Cancel my order")
        self.assertContains(r, '<div class="panel call" id="call-box">')
        self.assertContains(r, "555-0123")

    def test_data_endpoint_says_whether_cancel_is_possible(self):
        url = reverse("order_status_data", kwargs={"subdomain": "a", "token": self.token})
        self.assertTrue(self.client.get(url).json()["can_cancel"])
        self.set_status("confirmed")
        self.assertFalse(self.client.get(url).json()["can_cancel"])

    def test_kitchen_screen_says_cancelled_by_customer(self):
        self.client.post(self.cancel_url())
        self.client.force_login(self.kitchen)
        r = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))
        self.assertContains(r, "Cancelled by the customer")
from datetime import timedelta

from django.utils import timezone

from . import views as order_views
from .models import OrderEvent


def noon(days_ago=0):
    return timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=days_ago)


class CancelledOnKitchenScreenTests(TestCase):
    def setUp(self):
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        self.order = Order.objects.create(restaurant=self.a, customer_name="Sam", phone_number="3135550000")
        self.token = order_views.make_order_token(self.order)
        User = get_user_model()
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)

    def cancel_by_customer(self):
        self.client.post(reverse("cancel_order", kwargs={"subdomain": "a", "token": self.token}))

    def screen(self):
        self.client.force_login(self.kitchen)
        return self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))

    def test_fresh_cancellation_stays_at_the_top(self):
        self.cancel_by_customer()
        r = self.screen()
        self.assertContains(r, "Cancelled by the customer (1)")
        self.assertNotContains(r, "Finished today")  # not shown twice

    def test_it_does_not_trigger_the_new_order_sound(self):
        self.cancel_by_customer()
        self.assertContains(self.screen(), 'data-pending-ids=""')

    def test_after_ten_minutes_it_moves_to_finished(self):
        self.cancel_by_customer()
        Order.objects.filter(pk=self.order.pk).update(updated_at=timezone.now() - timedelta(minutes=11))
        r = self.screen()
        self.assertNotContains(r, "Cancelled by the customer (")
        self.assertContains(r, "Finished today")
        self.assertContains(r, "Order #%d" % self.order.pk)  # still on record

    def test_kitchen_rejections_do_not_use_the_red_section(self):
        self.client.force_login(self.kitchen)
        self.client.post(
            reverse("update_order_status", kwargs={"subdomain": "a", "order_id": self.order.pk}),
            {"status": "cancelled", "rejection_reason": "Sold out"},
        )
        r = self.screen()
        self.assertNotContains(r, "Cancelled by the customer (")
        self.assertContains(r, "Reason: <bdi>Sold out</bdi>")


class NoShowAndHistoryTests(TestCase):
    def setUp(self):
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        User = get_user_model()
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)

    def make(self, name, status="collected", days_ago=0, total="10.00"):
        order = Order.objects.create(
            restaurant=self.a, customer_name=name, phone_number="3135550000",
            status=status, total_price=Decimal(total),
        )
        Order.objects.filter(pk=order.pk).update(created_at=noon(days_ago), updated_at=noon(days_ago))
        return order

    def post_status(self, order, **data):
        self.client.force_login(self.kitchen)
        url = reverse("update_order_status", kwargs={"subdomain": "a", "order_id": order.pk})
        return self.client.post(url, data)

    def history(self, query=""):
        self.client.force_login(self.kitchen)
        return self.client.get(reverse("order_history", kwargs={"subdomain": "a"}) + query)

    # ----- no-show -----
    def test_a_ready_order_can_be_marked_no_show(self):
        order = self.make("Sam", status="ready")
        self.post_status(order, status="no_show")
        order.refresh_from_db()
        self.assertEqual(order.status, "no_show")
        self.assertEqual(order.payment_status, "unpaid")

    def accepted(self, **due_minutes_ago):
        """An accepted order whose pickup_time or ready_at was that many minutes ago."""
        order = self.make("Sam", status="confirmed")
        Order.objects.filter(pk=order.pk).update(
            **{field: timezone.now() - timedelta(minutes=m) for field, m in due_minutes_ago.items()})
        return order

    def kitchen_screen(self):
        self.client.force_login(self.kitchen)
        return self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))

    def test_accepted_order_well_past_its_time_can_be_no_show(self):
        # The kitchen forgot to tap "Ready for pickup": still a no-show, not a cancelled order.
        for field in ("ready_at", "pickup_time"):
            order = self.accepted(**{field: 16})
            self.assertContains(self.kitchen_screen(), 'value="no_show"')
            self.post_status(order, status="no_show")
            order.refresh_from_db()
            self.assertEqual(order.status, "no_show", field)
            self.assertEqual(order.events.get().action, OrderEvent.NO_SHOW)
            self.assertNotContains(self.kitchen_screen(), 'value="no_show"')

    def test_accepted_order_only_a_little_late_cannot_be_no_show(self):
        for field in ("ready_at", "pickup_time"):
            order = self.accepted(**{field: 10})
            self.assertNotContains(self.kitchen_screen(), 'value="no_show"')
            self.post_status(order, status="no_show")
            order.refresh_from_db()
            self.assertEqual(order.status, "confirmed", field)

    def test_ready_order_shows_one_no_show_button(self):
        self.make("Sam", status="ready")
        self.assertContains(self.kitchen_screen(), 'value="no_show"', count=1)

    def test_new_or_just_accepted_orders_cannot_be_no_show(self):
        for status in ("pending", "confirmed"):
            order = self.make("Sam", status=status)
            self.post_status(order, status="no_show")
            order.refresh_from_db()
            self.assertEqual(order.status, status)

    def test_no_show_is_final(self):
        order = self.make("Sam", status="no_show")
        self.post_status(order, status="collected")
        order.refresh_from_db()
        self.assertEqual(order.status, "no_show")

    def test_customer_sees_a_clear_message(self):
        order = self.make("Sam", status="no_show")
        token = order_views.make_order_token(order)
        r = self.client.get(reverse("order_status", kwargs={"subdomain": "a", "token": token}))
        self.assertContains(r, "Order not collected")

    def test_customer_cannot_cancel_a_no_show(self):
        order = self.make("Sam", status="no_show")
        token = order_views.make_order_token(order)
        self.client.post(reverse("cancel_order", kwargs={"subdomain": "a", "token": token}))
        order.refresh_from_db()
        self.assertEqual(order.status, "no_show")

    # ----- main screen and history -----
    def test_main_screen_shows_todays_finished_orders_only(self):
        self.make("Today Sam")
        self.make("Old Sam", days_ago=3)
        self.client.force_login(self.kitchen)
        r = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))
        self.assertContains(r, "Today Sam")
        self.assertNotContains(r, "Old Sam")

    def test_history_is_separated_by_day_newest_first(self):
        self.make("Today Sam")
        self.make("Yesterday Sam", days_ago=1)
        self.make("Older Sam", days_ago=3)
        r = self.history()
        body = r.content.decode()
        self.assertContains(r, "Today ·")
        self.assertContains(r, "Yesterday ·")
        self.assertLess(body.index("Today Sam"), body.index("Yesterday Sam"))
        self.assertLess(body.index("Yesterday Sam"), body.index("Older Sam"))

    def test_history_can_be_sorted_oldest_first(self):
        self.make("Today Sam")
        self.make("Older Sam", days_ago=3)
        body = self.history("?sort=old").content.decode()
        self.assertLess(body.index("Older Sam"), body.index("Today Sam"))

    def test_history_day_summary(self):
        self.make("A1", total="10.00")
        self.make("A2", total="5.50")
        self.make("A3", status="no_show")
        self.make("A4", status="cancelled")
        r = self.history()
        self.assertContains(r, "4 orders")
        self.assertContains(r, '<bdi dir="ltr">$15.50</bdi> collected')
        self.assertContains(r, "1 cancelled")
        self.assertContains(r, "1 no-show")

    def test_history_filters(self):
        self.make("Show Sam")
        self.make("Gone Sam", status="no_show")
        self.make("Far Sam", days_ago=20)
        only_no_shows = self.history("?status=no_show")
        self.assertContains(only_no_shows, "Gone Sam")
        self.assertNotContains(only_no_shows, "Show Sam")
        self.assertNotContains(self.history(), "Far Sam")  # default is the last 7 days
        start = (timezone.localdate() - timedelta(days=30)).isoformat()
        self.assertContains(self.history("?from=" + start), "Far Sam")

    def test_history_ignores_bad_dates(self):
        self.assertEqual(self.history("?from=banana&to=nope").status_code, 200)

    def test_history_needs_login(self):
        r = self.client.get(reverse("order_history", kwargs={"subdomain": "a"}))
        self.assertEqual(r.status_code, 302)

class FutureOrdersTests(TestCase):
    def setUp(self):
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        User = get_user_model()
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)

    def make(self, name="Sam", status="pending", pickup_in=None):
        pickup = timezone.now() + pickup_in if pickup_in is not None else None
        return Order.objects.create(
            restaurant=self.a, customer_name=name, phone_number="3135550000",
            status=status, pickup_time=pickup,
        )

    def screen(self):
        self.client.force_login(self.kitchen)
        return self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))

    def test_asap_orders_work_as_before(self):
        self.make()
        r = self.screen()
        self.assertContains(r, "New (1)")
        self.assertNotContains(r, "Future orders")

    def test_far_away_order_waits_under_future_orders(self):
        self.make(pickup_in=timedelta(days=3))
        r = self.screen()
        self.assertContains(r, "Future orders (1)")
        self.assertNotContains(r, "New (")

    def test_order_due_within_the_hour_is_active(self):
        self.make(pickup_in=timedelta(minutes=40))
        r = self.screen()
        self.assertContains(r, "New (1)")
        self.assertNotContains(r, "Future orders")

    def test_the_one_hour_boundary(self):
        self.make("Soon Sam", pickup_in=timedelta(minutes=59))
        self.make("Later Sam", pickup_in=timedelta(minutes=61))
        r = self.screen()
        self.assertContains(r, "New (1)")
        self.assertContains(r, "Future orders (1)")

    def test_scheduled_orders_are_labelled(self):
        self.make(pickup_in=timedelta(days=2))
        self.assertContains(self.screen(), "Scheduled pickup:")

    def test_a_new_future_order_still_rings(self):
        order = self.make(pickup_in=timedelta(days=2))
        self.assertContains(self.screen(), 'data-future-ids="%d,"' % order.pk)

    def test_accepted_future_order_has_no_ready_button(self):
        self.make(status="confirmed", pickup_in=timedelta(days=2))
        r = self.screen()
        self.assertContains(r, "Future orders (1)")
        self.assertNotContains(r, "Ready for pickup")

    def test_accepted_order_moves_up_when_due(self):
        self.make("Due Sam", status="confirmed", pickup_in=timedelta(minutes=30))
        r = self.screen()
        self.assertContains(r, "Accepted (1)")
        self.assertNotContains(r, "Future orders")

    def test_due_orders_are_sorted_by_pickup_time(self):
        self.make("First Sam", pickup_in=timedelta(minutes=50))
        self.make("Second Sam", pickup_in=timedelta(minutes=20))
        body = self.screen().content.decode()
        self.assertLess(body.index("Second Sam"), body.index("First Sam"))

    def test_future_orders_can_be_accepted_early(self):
        order = self.make(pickup_in=timedelta(days=2))
        self.client.force_login(self.kitchen)
        self.client.post(
            reverse("update_order_status", kwargs={"subdomain": "a", "order_id": order.pk}),
            {"status": "confirmed"},
        )
        order.refresh_from_db()
        self.assertEqual(order.status, "confirmed")

    def test_customer_page_shows_the_pickup_time(self):
        order = self.make(pickup_in=timedelta(days=2))
        token = order_views.make_order_token(order)
        r = self.client.get(reverse("order_status", kwargs={"subdomain": "a", "token": token}))
        self.assertContains(r, "Scheduled pickup:")

    def test_is_future_property(self):
        self.assertTrue(self.make(pickup_in=timedelta(days=1)).is_future)
        self.assertFalse(self.make(pickup_in=timedelta(minutes=30)).is_future)
        self.assertFalse(self.make().is_future)

class ScheduledKitchenRulesTests(TestCase):
    """Extra checks for the kitchen side of scheduled pickup and status rules."""

    def setUp(self):
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        User = get_user_model()
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)

    def make(self, name="Sam", status="pending", pickup_in=None):
        pickup = timezone.now() + pickup_in if pickup_in is not None else None
        return Order.objects.create(
            restaurant=self.a, customer_name=name, phone_number="3135550000",
            status=status, pickup_time=pickup,
        )

    def post_status(self, order, **data):
        self.client.force_login(self.kitchen)
        url = reverse("update_order_status", kwargs={"subdomain": "a", "order_id": order.pk})
        return self.client.post(url, data)

    def screen(self):
        self.client.force_login(self.kitchen)
        return self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))

    def status_of(self, order):
        order.refresh_from_db()
        return order.status

    # ----- scheduled orders -----
    def test_future_order_cannot_be_marked_ready_early(self):
        order = self.make(status="confirmed", pickup_in=timedelta(days=2))
        self.post_status(order, status="ready")
        self.assertEqual(self.status_of(order), "confirmed")

    def test_due_scheduled_order_can_be_marked_ready(self):
        order = self.make(status="confirmed", pickup_in=timedelta(minutes=30))
        self.post_status(order, status="ready")
        self.assertEqual(self.status_of(order), "ready")

    def test_future_order_can_be_rejected_with_a_reason(self):
        order = self.make(pickup_in=timedelta(days=2))
        self.post_status(order, status="cancelled", rejection_reason="Closed that day")
        self.assertEqual(self.status_of(order), "cancelled")

    def test_late_scheduled_order_is_still_active(self):
        # Pickup time already passed but nobody accepted it: it must not disappear.
        self.make(pickup_in=timedelta(minutes=-20))
        r = self.screen()
        self.assertContains(r, "New (1)")
        self.assertNotContains(r, "Future orders")

    def test_ready_scheduled_order_is_not_in_future_list(self):
        self.make(status="ready", pickup_in=timedelta(days=2))
        self.assertNotContains(self.screen(), "Future orders")

    def test_finished_scheduled_order_is_not_in_future_list(self):
        self.make(status="cancelled", pickup_in=timedelta(days=2))
        self.assertNotContains(self.screen(), "Future orders")

    def test_accepted_future_order_does_not_ring(self):
        order = self.make(status="confirmed", pickup_in=timedelta(days=2))
        self.assertNotContains(self.screen(), 'data-future-ids="%d,"' % order.pk)

    def test_order_placed_days_ago_and_collected_today_shows_as_finished_today(self):
        order = self.make(status="collected", pickup_in=timedelta(minutes=-5))
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(days=3))
        self.assertContains(self.screen(), "Finished today (1)")

    def test_customer_can_cancel_a_pending_future_order(self):
        order = self.make(pickup_in=timedelta(days=2))
        token = order_views.make_order_token(order)
        self.client.post(reverse("cancel_order", kwargs={"subdomain": "a", "token": token}))
        self.assertEqual(self.status_of(order), "cancelled")

    # ----- status rules -----
    def test_steps_cannot_be_skipped(self):
        for start, jump in [("pending", "ready"), ("pending", "collected"), ("confirmed", "collected")]:
            order = self.make(status=start)
            self.post_status(order, status=jump)
            self.assertEqual(self.status_of(order), start, f"{start} -> {jump} should be refused")

    def test_orders_cannot_go_backwards(self):
        for start, back in [("confirmed", "pending"), ("ready", "confirmed"), ("ready", "pending")]:
            order = self.make(status=start)
            self.post_status(order, status=back)
            self.assertEqual(self.status_of(order), start, f"{start} -> {back} should be refused")

    def test_finished_orders_are_final(self):
        for final in ("collected", "cancelled", "no_show"):
            for target in ("pending", "confirmed", "ready", "collected", "cancelled", "no_show"):
                order = self.make(status=final)
                self.post_status(order, status=target, rejection_reason="x")
                self.assertEqual(self.status_of(order), final, f"{final} -> {target} should be refused")

    def test_stale_screen_cannot_overwrite_a_newer_change(self):
        # The kitchen loaded the order while pending; the customer cancels; then the kitchen taps Accept.
        order = self.make()
        Order.objects.filter(pk=order.pk).update(status="cancelled", rejection_reason=Order.CANCELLED_BY_CUSTOMER)
        self.post_status(order, status="confirmed")
        self.assertEqual(self.status_of(order), "cancelled")


class WaitTimeOnAcceptTests(TestCase):
    """Step 2: the kitchen picks a wait time when accepting an as-soon-as-possible order."""

    def setUp(self):
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        User = get_user_model()
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)

    def make(self, status="pending", pickup_in=None, ready_in=None):
        now = timezone.now()
        return Order.objects.create(
            restaurant=self.a, customer_name="Sam", phone_number="3135550000", status=status,
            pickup_time=now + pickup_in if pickup_in is not None else None,
            ready_at=now + ready_in if ready_in is not None else None,
        )

    def accept(self, order, **extra):
        self.client.force_login(self.kitchen)
        url = reverse("update_order_status", kwargs={"subdomain": "a", "order_id": order.pk})
        return self.client.post(url, {"status": "confirmed", **extra})

    def screen(self):
        self.client.force_login(self.kitchen)
        return self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))

    def customer_data(self, order):
        token = order_views.make_order_token(order)
        return self.client.get(reverse("order_status_data", kwargs={"subdomain": "a", "token": token})).json()

    # ----- accepting -----
    def test_accept_with_a_wait_time_stores_the_ready_time(self):
        order = self.make()
        before = timezone.now()
        self.accept(order, wait_minutes="30")
        order.refresh_from_db()
        self.assertEqual(order.status, "confirmed")
        # Rounded up to the next 5 minutes, so between 30 and 35 minutes from now.
        self.assertGreaterEqual(order.ready_at, before + timedelta(minutes=30))
        self.assertLessEqual(order.ready_at, before + timedelta(minutes=35, seconds=5))
        self.assertEqual(order.ready_at.minute % 5, 0)
        self.assertEqual(order.ready_at.second, 0)

    def test_every_offered_wait_time_is_accepted(self):
        for minutes in order_views.ALLOWED_WAIT_MINUTES:
            order = self.make()
            self.accept(order, wait_minutes=str(minutes))
            order.refresh_from_db()
            self.assertEqual(order.status, "confirmed", f"{minutes} min should be allowed")

    def test_asap_order_cannot_be_accepted_without_a_wait_time(self):
        order = self.make()
        self.accept(order)
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
        self.assertIsNone(order.ready_at)

    def test_made_up_wait_times_are_refused(self):
        for bad in ["7", "0", "-15", "600", "abc", "30.5", ""]:
            order = self.make()
            self.accept(order, wait_minutes=bad)
            order.refresh_from_db()
            self.assertEqual(order.status, "pending", f"wait_minutes={bad!r} should be refused")

    def test_scheduled_order_is_accepted_without_a_wait_time(self):
        order = self.make(pickup_in=timedelta(minutes=40))
        self.accept(order)
        order.refresh_from_db()
        self.assertEqual(order.status, "confirmed")
        self.assertIsNone(order.ready_at)

    def test_scheduled_order_ignores_a_wait_time(self):
        order = self.make(pickup_in=timedelta(days=2))
        self.accept(order, wait_minutes="15")
        order.refresh_from_db()
        self.assertEqual(order.status, "confirmed")
        self.assertIsNone(order.ready_at)

    def test_accepting_twice_keeps_the_first_promise(self):
        order = self.make()
        self.accept(order, wait_minutes="15")
        order.refresh_from_db()
        first = order.ready_at
        self.accept(order, wait_minutes="180")
        order.refresh_from_db()
        self.assertEqual(order.ready_at, first)

    def test_customer_cancel_beats_a_late_accept(self):
        order = self.make()
        Order.objects.filter(pk=order.pk).update(status="cancelled", rejection_reason=Order.CANCELLED_BY_CUSTOMER)
        self.accept(order, wait_minutes="30")
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertIsNone(order.ready_at)

    # ----- kitchen screen -----
    def test_new_asap_order_shows_wait_buttons(self):
        self.make()
        r = self.screen()
        self.assertContains(r, "Accept · ready in:")
        for label in ["15 min", "30 min", "45 min", "1 hour", "1 h 30 min", "2 hours"]:
            self.assertContains(r, label)

    def test_new_scheduled_order_shows_plain_accept(self):
        self.make(pickup_in=timedelta(minutes=40))
        r = self.screen()
        self.assertNotContains(r, "Accept · ready in:")
        self.assertContains(r, ">Accept</button>")

    def test_accepted_order_shows_promised_time(self):
        self.make(status="confirmed", ready_in=timedelta(minutes=20))
        r = self.screen()
        self.assertContains(r, "Promised for")
        self.assertNotContains(r, "running late")

    def test_accepted_order_past_its_time_shows_running_late(self):
        self.make(status="confirmed", ready_in=timedelta(minutes=-5))
        self.assertContains(self.screen(), "running late")

    # ----- customer page -----
    def test_customer_sees_the_ready_time(self):
        order = self.make(status="confirmed", ready_in=timedelta(minutes=30))
        expected = order_views.clock(order.ready_at)
        self.assertEqual(self.customer_data(order)["ready_note"], "Ready at about " + expected)
        token = order_views.make_order_token(order)
        page = self.client.get(reverse("order_status", kwargs={"subdomain": "a", "token": token}))
        self.assertContains(page, "Ready at about " + expected)

    def test_customer_is_told_when_it_is_running_late(self):
        order = self.make(status="confirmed", ready_in=timedelta(minutes=-5))
        self.assertIn("Running a little late", self.customer_data(order)["ready_note"])

    def test_no_ready_note_before_accept_or_once_ready(self):
        self.assertEqual(self.customer_data(self.make())["ready_note"], "")
        ready = self.make(status="ready", ready_in=timedelta(minutes=10))
        self.assertEqual(self.customer_data(ready)["ready_note"], "")

    def test_no_ready_note_for_scheduled_orders(self):
        order = self.make(status="confirmed", pickup_in=timedelta(minutes=40))
        self.assertEqual(self.customer_data(order)["ready_note"], "")

    # ----- helpers -----
    def test_promised_ready_time_rounds_up_to_five_minutes(self):
        from datetime import datetime, timezone as dt_tz
        at = lambda h, m, s=0: datetime(2026, 12, 7, h, m, s, tzinfo=dt_tz.utc)
        self.assertEqual(order_views.promised_ready_time(at(18, 13, 20), 30), at(18, 45))
        self.assertEqual(order_views.promised_ready_time(at(18, 15), 30), at(18, 45))
        self.assertEqual(order_views.promised_ready_time(at(18, 15, 1), 30), at(18, 50))
        self.assertEqual(order_views.promised_ready_time(at(23, 58), 15), at(0, 15) + timedelta(days=1))

    def test_wait_labels(self):
        self.assertEqual(order_views.wait_label(15), "15 min")
        self.assertEqual(order_views.wait_label(60), "1 hour")
        self.assertEqual(order_views.wait_label(75), "1 h 15 min")
        self.assertEqual(order_views.wait_label(180), "3 hours")

    # ----- +10 min -----
    def delay(self, order):
        self.client.force_login(self.kitchen)
        return self.client.post(reverse("delay_order", kwargs={"subdomain": "a", "order_id": order.pk}))

    def test_plus_ten_pushes_the_promise_back(self):
        order = self.make(status="confirmed")
        promised = order_views.promised_ready_time(timezone.now(), 20)
        Order.objects.filter(pk=order.pk).update(ready_at=promised)
        self.delay(order)
        order.refresh_from_db()
        self.assertEqual(order.ready_at, promised + timedelta(minutes=10))

    def test_plus_ten_twice_adds_twenty(self):
        order = self.make(status="confirmed")
        promised = order_views.promised_ready_time(timezone.now(), 20)
        Order.objects.filter(pk=order.pk).update(ready_at=promised)
        self.delay(order)
        self.delay(order)
        order.refresh_from_db()
        self.assertEqual(order.ready_at, promised + timedelta(minutes=20))

    def test_plus_ten_on_a_late_order_counts_from_now(self):
        order = self.make(status="confirmed", ready_in=timedelta(minutes=-30))
        before = timezone.now()
        self.delay(order)
        order.refresh_from_db()
        self.assertGreaterEqual(order.ready_at, before + timedelta(minutes=10))
        self.assertFalse(order.is_running_late)

    def test_plus_ten_stops_at_three_hours(self):
        order = self.make(status="confirmed", ready_in=timedelta(minutes=175))
        old = order.ready_at
        self.delay(order)
        order.refresh_from_db()
        self.assertEqual(order.ready_at, old)

    def test_plus_ten_only_works_on_accepted_asap_orders(self):
        for status in ("pending", "ready", "collected", "cancelled", "no_show"):
            order = self.make(status=status, ready_in=timedelta(minutes=20))
            old = order.ready_at
            self.delay(order)
            order.refresh_from_db()
            self.assertEqual(order.ready_at, old, f"{status} should not change")
        scheduled = self.make(status="confirmed", pickup_in=timedelta(minutes=40))
        self.delay(scheduled)
        scheduled.refresh_from_db()
        self.assertIsNone(scheduled.ready_at)

    def test_plus_ten_needs_staff_of_this_restaurant(self):
        order = self.make(status="confirmed", ready_in=timedelta(minutes=20))
        old = order.ready_at
        r = self.client.post(reverse("delay_order", kwargs={"subdomain": "a", "order_id": order.pk}))
        self.assertEqual(r.status_code, 302)
        b = Restaurant.objects.create(name="B", subdomain="b")
        other = get_user_model().objects.create_user("kitchen_b", password="pw12345!")
        StaffProfile.objects.create(user=other, restaurant=b)
        self.client.force_login(other)
        self.client.post(reverse("delay_order", kwargs={"subdomain": "a", "order_id": order.pk}))
        order.refresh_from_db()
        self.assertEqual(order.ready_at, old)

    def test_accepted_asap_card_has_plus_ten_button(self):
        self.make(status="confirmed", ready_in=timedelta(minutes=20))
        self.assertContains(self.screen(), "+10 min")

    def test_customer_sees_the_new_time_after_plus_ten(self):
        order = self.make(status="confirmed")
        Order.objects.filter(pk=order.pk).update(ready_at=order_views.promised_ready_time(timezone.now(), 20))
        self.delay(order)
        order.refresh_from_db()
        self.assertEqual(self.customer_data(order)["ready_note"], "Ready at about " + order_views.clock(order.ready_at))

    # ----- order of the Accepted list -----
    def test_accepted_orders_are_sorted_by_when_they_are_due(self):
        Order.objects.create(restaurant=self.a, customer_name="Slow Sam", phone_number="1", status="confirmed",
                             ready_at=timezone.now() + timedelta(minutes=60))
        Order.objects.create(restaurant=self.a, customer_name="Quick Kim", phone_number="2", status="confirmed",
                             ready_at=timezone.now() + timedelta(minutes=15))
        Order.objects.create(restaurant=self.a, customer_name="Booked Bo", phone_number="3", status="confirmed",
                             pickup_time=timezone.now() + timedelta(minutes=30))
        body = self.screen().content.decode()
        self.assertLess(body.index("Quick Kim"), body.index("Booked Bo"))
        self.assertLess(body.index("Booked Bo"), body.index("Slow Sam"))

    # ----- first tap -----
    def test_sound_hint_floats_so_the_first_tap_is_not_lost(self):
        # The hint must be out of the page flow; otherwise hiding it moves the buttons under the finger.
        self.assertContains(self.screen(), "#sound-hint { display: none; position: fixed;")


from datetime import datetime as dt, time as clock_time
from zoneinfo import ZoneInfo

from django import forms as django_forms

from . import pickup_slots

DETROIT = ZoneInfo("America/Detroit")


def local(year, month, day, hour, minute=0):
    return dt(year, month, day, hour, minute, tzinfo=DETROIT)


class PickupSlotRulesTests(TestCase):
    """The slot rules on their own, with a fixed "now" so results never depend on the clock."""

    def setUp(self):
        self.r = Restaurant.objects.create(
            name="Slots", subdomain="slots", opens_at=clock_time(11, 0), closes_at=clock_time(21, 0)
        )
        # Monday Dec 7 2026, 10:00 AM local time, before opening.
        self.now = local(2026, 12, 7, 10, 0)

    def all_slots(self, now=None):
        return [s for _, slots in pickup_slots.available_slots(self.r, now or self.now) for s in slots]

    def test_slots_run_every_30_minutes_from_opening_to_closing(self):
        today = pickup_slots.available_slots(self.r, self.now)[0]
        # No pickup right at opening: the first slot is 30 minutes after (opens 11:00, first 11:30).
        self.assertEqual(today[1][0], local(2026, 12, 7, 11, 30))
        self.assertEqual(today[1][1], local(2026, 12, 7, 12, 0))
        # The last slot starts 30 minutes before closing.
        self.assertEqual(today[1][-1], local(2026, 12, 7, 20, 30))
        self.assertEqual(len(today[1]), 19)

    def test_opening_time_itself_is_refused(self):
        with self.assertRaises(django_forms.ValidationError):
            pickup_slots.parse_pickup_choice(self.r, "2026-12-08T11:00", self.now)
        self.assertEqual(pickup_slots.parse_pickup_choice(self.r, "2026-12-08T11:30", self.now),
                         local(2026, 12, 8, 11, 30))

    def test_no_slots_too_soon_or_in_the_past(self):
        now = local(2026, 12, 7, 14, 10)
        first = self.all_slots(now)[0]
        # 14:10 + 30 min lead = 14:40, so 15:00 is the first slot.
        self.assertEqual(first, local(2026, 12, 7, 15, 0))

    def test_no_slots_more_than_7_days_ahead(self):
        slots = self.all_slots()
        self.assertLessEqual(slots[-1], self.now + timedelta(days=7))
        # Dec 14 opens at 11:00, which is past now + 7 days (10:00), so the last day is Dec 13.
        self.assertEqual(slots[-1], local(2026, 12, 13, 20, 30))

    def test_closes_after_midnight(self):
        self.r.opens_at, self.r.closes_at = clock_time(17, 0), clock_time(2, 0)
        now = local(2026, 12, 7, 16, 0)
        today_day, today_slots = pickup_slots.available_slots(self.r, now)[0]
        self.assertEqual(today_slots[0], local(2026, 12, 7, 17, 30))
        self.assertEqual(today_slots[-1], local(2026, 12, 8, 1, 30))
        self.assertEqual(pickup_slots.slot_label(today_slots[-1], today_day), "1:30 AM (Tue)")

    def test_after_midnight_slots_of_last_night_show_under_today(self):
        self.r.opens_at, self.r.closes_at = clock_time(17, 0), clock_time(2, 0)
        now = local(2026, 12, 8, 0, 15)  # Tuesday, 12:15 AM, still open from Monday night
        groups = pickup_slots.available_slots(self.r, now)
        self.assertEqual(groups[0][0], now.date())
        self.assertEqual(groups[0][1][0], local(2026, 12, 8, 1, 0))
        self.assertEqual(groups[0][1][2], local(2026, 12, 8, 17, 30))
        self.assertEqual(len([d for d, _ in groups if d == now.date()]), 1)

    def test_same_open_and_close_time_means_24_hours(self):
        self.r.opens_at = self.r.closes_at = clock_time(0, 0)
        slots = pickup_slots.slots_for_business_day(self.r, local(2026, 12, 7, 0).date())
        self.assertEqual(len(slots), 48)
        self.assertEqual(pickup_slots.hours_label(self.r), "Open 24 hours")

    def test_daylight_saving_night_skips_missing_times(self):
        # March 14 2027: clocks jump from 2:00 AM to 3:00 AM.
        self.r.opens_at, self.r.closes_at = clock_time(18, 0), clock_time(4, 0)
        slots = pickup_slots.slots_for_business_day(self.r, local(2027, 3, 13, 0).date())
        times = [timezone.localtime(s).strftime("%H:%M") for s in slots]
        self.assertNotIn("02:00", times)
        self.assertNotIn("02:30", times)
        self.assertIn("01:30", times)
        self.assertIn("03:00", times)
        self.assertEqual(len(times), len(set(slots)))

    def test_parse_accepts_asap_and_a_valid_slot(self):
        self.assertIsNone(pickup_slots.parse_pickup_choice(self.r, "asap", self.now))
        self.assertIsNone(pickup_slots.parse_pickup_choice(self.r, "", self.now))
        self.assertEqual(
            pickup_slots.parse_pickup_choice(self.r, "2026-12-08T12:30", self.now),
            local(2026, 12, 8, 12, 30),
        )

    def assertRejected(self, value, words):
        with self.assertRaises(django_forms.ValidationError) as caught:
            pickup_slots.parse_pickup_choice(self.r, value, self.now)
        self.assertIn(words, " ".join(caught.exception.messages))

    def test_parse_rejects_past_and_too_soon(self):
        self.assertRejected("2026-12-06T12:00", "too soon or has passed")
        self.assertRejected("2026-12-07T10:15", "too soon or has passed")

    def test_parse_rejects_more_than_7_days_ahead(self):
        self.assertRejected("2026-12-15T12:00", "up to 7 days ahead")

    def test_parse_rejects_outside_opening_hours(self):
        self.assertRejected("2026-12-08T22:00", "closed at that time")
        self.assertRejected("2026-12-08T20:45", "closed at that time")  # not on a slot mark
        self.assertRejected("2026-12-08T21:00", "closed at that time")  # closing time itself

    def test_parse_rejects_garbage(self):
        self.assertRejected("tomorrow please", "pick a pickup time from the list")


class CheckoutPickupTimeTests(TestCase):
    """The checkout page itself. The restaurant is open 24 hours so these never depend on the clock."""

    def setUp(self):
        self.r = Restaurant.objects.create(
            name="Late Bowl", subdomain="late-bowl", opens_at=clock_time(0, 0), closes_at=clock_time(0, 0)
        )
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains")
        self.item = MenuItem.objects.create(category=cat, name="Rice Bowl", price=Decimal("10.00"))
        self.client.post(f"/menu/{self.r.subdomain}/add/", {"item_id": self.item.pk, "quantity": 1})
        self.url = f"/menu/{self.r.subdomain}/checkout/"

    def place(self, pickup_slot):
        return self.client.post(self.url, {
            "customer_name": "Sam", "phone_number": "313-555-0100", "pickup_slot": pickup_slot,
        })

    def test_checkout_page_offers_asap_and_slots(self):
        r = self.client.get(self.url)
        self.assertContains(r, "As soon as possible")
        self.assertContains(r, 'name="pickup_slot"')
        self.assertContains(r, "Open 24 hours")
        self.assertContains(r, "Tomorrow")

    def test_asap_order_has_no_pickup_time(self):
        self.place("asap")
        self.assertIsNone(Order.objects.get().pickup_time)

    def test_missing_pickup_field_means_asap(self):
        self.client.post(self.url, {"customer_name": "Sam", "phone_number": "313-555-0100"})
        self.assertIsNone(Order.objects.get().pickup_time)

    def test_picked_slot_is_saved_as_pickup_time(self):
        slot = pickup_slots.available_slots(self.r)[1][1][4]
        self.place(pickup_slots.slot_value(slot))
        self.assertEqual(Order.objects.get().pickup_time, slot)

    def test_scheduled_order_shows_under_future_orders(self):
        slot = pickup_slots.available_slots(self.r)[1][1][-1]
        self.place(pickup_slots.slot_value(slot))
        order = Order.objects.get()
        self.assertTrue(order.is_future)

    def test_bad_slot_is_refused_and_no_order_is_made(self):
        r = self.place("2020-01-01T12:00")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "too soon or has passed")
        self.assertEqual(Order.objects.count(), 0)

    def test_closed_time_is_refused(self):
        self.r.opens_at, self.r.closes_at = clock_time(11, 0), clock_time(21, 0)
        self.r.save()
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        r = self.place(f"{tomorrow}T23:00")
        self.assertContains(r, "closed at that time")
        self.assertEqual(Order.objects.count(), 0)


from django.utils.formats import date_format


class ScheduleDaysTests(TestCase):
    """The day picker data: weekday + date, only days that still have times."""

    def setUp(self):
        self.r = Restaurant.objects.create(
            name="Days", subdomain="days", opens_at=clock_time(11, 0), closes_at=clock_time(21, 0)
        )

    def test_days_have_weekday_date_and_today_tomorrow_tags(self):
        days = pickup_slots.schedule_days(self.r, local(2026, 12, 7, 10, 0))  # Monday 10 AM
        self.assertEqual(days[0]["key"], "2026-12-07")
        self.assertEqual(days[0]["tag"], "Today")
        self.assertEqual(days[0]["weekday"], "Mon")
        self.assertEqual(days[0]["date"], "Dec 7")
        self.assertEqual(days[1]["tag"], "Tomorrow")
        self.assertEqual(days[1]["full"], "Tue, Dec 8")
        self.assertEqual(days[2]["tag"], "")
        self.assertEqual(days[0]["slots"][0], {"value": "2026-12-07T11:30", "label": "11:30 AM"})
        self.assertEqual(len(days), 7)  # Dec 7 to Dec 13

    def test_today_is_left_out_once_it_has_no_times_left(self):
        days = pickup_slots.schedule_days(self.r, local(2026, 12, 7, 20, 45))  # after the last slot
        self.assertEqual(days[0]["key"], "2026-12-08")
        self.assertEqual(days[0]["tag"], "Tomorrow")

    def test_day_picker_matches_the_slot_rules(self):
        now = local(2026, 12, 7, 14, 10)
        from_days = [s["value"] for d in pickup_slots.schedule_days(self.r, now) for s in d["slots"]]
        from_rules = [pickup_slots.slot_value(s) for _, ss in pickup_slots.available_slots(self.r, now) for s in ss]
        self.assertEqual(from_days, from_rules)


class CheckoutScheduleButtonsTests(TestCase):
    """The new checkout layout: ASAP by default, Schedule pickup reveals day then time."""

    def setUp(self):
        self.r = Restaurant.objects.create(
            name="Late Bowl", subdomain="late-bowl", opens_at=clock_time(0, 0), closes_at=clock_time(0, 0)
        )
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains")
        item = MenuItem.objects.create(category=cat, name="Rice Bowl", price=Decimal("10.00"))
        self.client.post(f"/menu/{self.r.subdomain}/add/", {"item_id": item.pk, "quantity": 1})
        self.url = f"/menu/{self.r.subdomain}/checkout/"

    def post(self, **extra):
        data = {"customer_name": "Sam", "phone_number": "313-555-0100"}
        data.update(extra)
        return self.client.post(self.url, data)

    def a_slot(self):
        return pickup_slots.slot_value(pickup_slots.available_slots(self.r)[1][1][4])

    def test_asap_is_checked_by_default(self):
        r = self.client.get(self.url)
        self.assertContains(r, '<input type="radio" name="pickup_mode" value="asap" checked>', html=False)
        self.assertContains(r, '<input type="radio" name="pickup_mode" value="schedule">', html=False)
        self.assertContains(r, "Schedule pickup")
        self.assertNotContains(r, "<select")

    def test_page_shows_day_buttons_with_weekday_and_date(self):
        r = self.client.get(self.url)
        tomorrow = timezone.localdate() + timedelta(days=1)
        self.assertContains(r, f'name="pickup_day" value="{tomorrow.isoformat()}"')
        self.assertContains(r, date_format(tomorrow, "D, M j"))
        self.assertContains(r, 'name="pickup_slot"')

    def test_schedule_with_a_time_saves_it(self):
        slot = self.a_slot()
        self.post(pickup_mode="schedule", pickup_slot=slot)
        self.assertEqual(timezone.localtime(Order.objects.get().pickup_time).strftime("%Y-%m-%dT%H:%M"), slot)

    def test_schedule_without_a_time_is_refused(self):
        r = self.post(pickup_mode="schedule")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Please pick a day and a time")
        self.assertEqual(Order.objects.count(), 0)

    def test_asap_wins_over_a_time_tapped_earlier(self):
        self.post(pickup_mode="asap", pickup_slot=self.a_slot())
        self.assertIsNone(Order.objects.get().pickup_time)

    def test_schedule_still_checks_the_time_on_the_server(self):
        r = self.post(pickup_mode="schedule", pickup_slot="2020-01-01T12:00")
        self.assertContains(r, "too soon or has passed")
        self.assertEqual(Order.objects.count(), 0)

    def test_choice_is_kept_when_another_field_has_an_error(self):
        slot = self.a_slot()
        r = self.post(pickup_mode="schedule", pickup_slot=slot, phone_number="12")
        self.assertContains(r, "10-digit US phone number")
        self.assertContains(r, '<input type="radio" name="pickup_mode" value="schedule" checked>', html=False)
        self.assertContains(r, f'value="{slot}"')
        self.assertRegex(r.content.decode(), rf'value="{slot}"[^>]* checked>')
        self.assertContains(r, f'name="pickup_day" value="{slot[:10]}" checked')

    def test_no_schedule_button_when_no_times_are_left(self):
        from unittest import mock
        with mock.patch.object(pickup_slots, "available_slots", return_value=[]):
            r = self.client.get(self.url)
        self.assertContains(r, "As soon as possible")
        self.assertNotContains(r, 'value="schedule"')
        self.assertContains(r, "available right now")


# ---------------------------------------------------------------------------
# Step 4: paused, closed, after hours and the last 15 minutes before closing.
# ASAP is not offered then, but customers can still schedule a pickup.
# ---------------------------------------------------------------------------
from unittest import mock


def detroit(y, mo, d, h, mi):
    """An aware datetime in the site time zone (America/Detroit)."""
    return timezone.make_aware(dt(y, mo, d, h, mi))


class OrderingModeRulesTests(TestCase):
    """pickup_slots.ordering_mode with a fixed clock. Hours 11:00 AM to 9:00 PM."""

    def setUp(self):
        self.r = Restaurant.objects.create(
            name="Hours", subdomain="hours", opens_at=clock_time(11, 0), closes_at=clock_time(21, 0)
        )

    def mode(self, h, mi):
        return pickup_slots.ordering_mode(self.r, detroit(2027, 1, 13, h, mi))

    def test_open_during_hours(self):
        self.assertEqual(self.mode(11, 0), pickup_slots.OPEN)
        self.assertEqual(self.mode(20, 44), pickup_slots.OPEN)

    def test_last_15_minutes_before_closing(self):
        self.assertEqual(self.mode(20, 45), pickup_slots.LAST_ORDERS)
        self.assertEqual(self.mode(20, 59), pickup_slots.LAST_ORDERS)

    def test_after_closing_and_before_opening(self):
        self.assertEqual(self.mode(21, 0), pickup_slots.AFTER_HOURS)
        self.assertEqual(self.mode(23, 30), pickup_slots.AFTER_HOURS)
        self.assertEqual(self.mode(10, 59), pickup_slots.AFTER_HOURS)

    def test_closing_after_midnight(self):
        self.r.opens_at, self.r.closes_at = clock_time(17, 0), clock_time(2, 0)
        self.assertEqual(self.mode(23, 0), pickup_slots.OPEN)
        self.assertEqual(self.mode(1, 44), pickup_slots.OPEN)  # still yesterday's business day
        self.assertEqual(self.mode(1, 50), pickup_slots.LAST_ORDERS)
        self.assertEqual(self.mode(2, 0), pickup_slots.AFTER_HOURS)
        self.assertEqual(self.mode(16, 0), pickup_slots.AFTER_HOURS)

    def test_open_24_hours_never_closes_by_itself(self):
        self.r.opens_at = self.r.closes_at = clock_time(0, 0)
        for h in (0, 3, 23):
            self.assertEqual(self.mode(h, 50), pickup_slots.OPEN)

    def test_staff_switch_wins_over_the_hours(self):
        self.r.ordering_status = "paused"
        self.assertEqual(self.mode(13, 0), pickup_slots.PAUSED)
        self.r.ordering_status = "closed"
        self.assertEqual(self.mode(13, 0), pickup_slots.CLOSED)

    def test_notice_text(self):
        now = detroit(2027, 1, 13, 20, 50)
        self.assertIn("last orders are 15 minutes before closing", pickup_slots.ordering_notice(self.r, now))
        self.assertEqual(pickup_slots.ordering_notice(self.r, detroit(2027, 1, 13, 13, 0)), "")
        self.r.ordering_status = "paused"
        self.assertIn("paused", pickup_slots.ordering_notice(self.r, now))
        self.assertIn("schedule a pickup", pickup_slots.ordering_notice(self.r, now))


class ScheduledOnlyCheckoutTests(TestCase):
    """The customer pages with the clock fixed. Hours 11:00 AM to 9:00 PM."""

    def setUp(self):
        self.r = Restaurant.objects.create(
            name="Hours", subdomain="hours", opens_at=clock_time(11, 0), closes_at=clock_time(21, 0)
        )
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains")
        self.item = MenuItem.objects.create(category=cat, name="Rice Bowl", price=Decimal("10.00"))
        self.url = f"/menu/{self.r.subdomain}/checkout/"
        self.at(13, 0)  # lunch time: open
        self.client.post(f"/menu/{self.r.subdomain}/add/", {"item_id": self.item.pk, "quantity": 1})

    def at(self, h, mi):
        """Freeze the clock at this time on Wed Jan 13, 2027."""
        patcher = mock.patch("django.utils.timezone.now", return_value=detroit(2027, 1, 13, h, mi))
        patcher.start()
        self.addCleanup(patcher.stop)

    def place(self, **extra):
        data = {"customer_name": "Sam", "phone_number": "313-555-0100"}
        data.update(extra)
        return self.client.post(self.url, data)

    def tomorrow_noon(self):
        return "2027-01-14T12:00"

    # ----- open: nothing changes -----
    def test_open_offers_asap_and_no_notice(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'value="asap" checked')
        self.assertNotContains(r, 'class="notice"')
        self.assertContains(self.client.get(f"/menu/{self.r.subdomain}/"), "Open now")

    # ----- last 15 minutes -----
    def test_last_15_minutes_hides_asap_and_shows_notice(self):
        self.at(20, 50)
        r = self.client.get(self.url)
        self.assertNotContains(r, 'name="pickup_mode" value="asap"')
        self.assertContains(r, '<input type="radio" name="pickup_mode" value="schedule" checked>', html=False)
        self.assertContains(r, "last orders are 15 minutes before closing")

    def test_asap_is_refused_on_the_server_in_the_last_15_minutes(self):
        self.at(20, 50)
        r = self.place(pickup_mode="asap")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "isn&#x27;t available right now")
        self.assertEqual(Order.objects.count(), 0)

    def test_no_pickup_fields_at_all_is_refused_when_closed(self):
        self.at(22, 0)
        self.place()
        self.assertEqual(Order.objects.count(), 0)

    def test_scheduled_order_works_after_hours(self):
        self.at(22, 0)
        r = self.place(pickup_mode="schedule", pickup_slot=self.tomorrow_noon())
        self.assertEqual(r.status_code, 302)
        order = Order.objects.get()
        self.assertEqual(order.pickup_time, detroit(2027, 1, 14, 12, 0))
        self.assertEqual(order.status, "pending")

    def test_menu_says_closed_and_still_lets_you_add_items(self):
        self.at(22, 0)
        r = self.client.get(f"/menu/{self.r.subdomain}/")
        self.assertContains(r, "Closed")
        self.assertContains(r, "schedule a pickup for later")
        self.assertContains(r, 'class="ctl"')  # the add buttons are there
        self.client.post(f"/menu/{self.r.subdomain}/add/", {"item_id": self.item.pk, "quantity": 1})
        self.assertContains(self.client.get(f"/menu/{self.r.subdomain}/cart/"), "Schedule a pickup")

    # ----- staff pressed Paused or Closed -----
    def test_paused_allows_scheduled_but_not_asap(self):
        self.r.ordering_status = "paused"
        self.r.save()
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Online orders are paused")
        self.place(pickup_mode="asap")
        self.assertEqual(Order.objects.count(), 0)
        self.place(pickup_mode="schedule", pickup_slot=self.tomorrow_noon())
        self.assertEqual(Order.objects.count(), 1)

    def test_closed_switch_during_hours_allows_scheduled_only(self):
        self.r.ordering_status = "closed"
        self.r.save()
        self.assertContains(self.client.get(f"/menu/{self.r.subdomain}/"), "We&#x27;re closed for the rest of today")
        self.place(pickup_mode="asap")
        self.assertEqual(Order.objects.count(), 0)
        self.place(pickup_mode="schedule", pickup_slot=self.tomorrow_noon())
        self.assertEqual(Order.objects.count(), 1)

    def test_nothing_to_schedule_blocks_ordering(self):
        self.at(22, 0)
        with mock.patch.object(pickup_slots, "available_slots", return_value=[]):
            r = self.client.get(self.url)
            self.assertEqual(r.status_code, 302)
            menu = self.client.get(f"/menu/{self.r.subdomain}/")
            self.assertContains(menu, "aren&#x27;t taking orders right now")
            self.assertNotContains(menu, 'class="ctl"')


class ChangePickupTimeTests(TestCase):
    """Staff change the pickup time when a customer calls. Only the time, never the items."""

    def setUp(self):
        # Open 24 hours, so there are always slots whatever time the tests run.
        self.r = Restaurant.objects.create(
            name="Call Bowl", subdomain="call-bowl", opens_at=clock_time(0, 0), closes_at=clock_time(0, 0)
        )
        User = get_user_model()
        self.kitchen = User.objects.create_user("kitchen_call", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.r)
        self.client.force_login(self.kitchen)
        # A slot tomorrow, and a different one the day after: both always valid.
        groups = pickup_slots.available_slots(self.r)
        self.slot = groups[1][1][4]
        self.other_slot = groups[2][1][6]

    def make(self, status="pending", pickup_time=None, ready_at=None, restaurant=None):
        return Order.objects.create(
            restaurant=restaurant or self.r, customer_name="Sam", phone_number="3135550000",
            status=status, pickup_time=pickup_time, ready_at=ready_at,
        )

    def url(self, order, subdomain="call-bowl"):
        return reverse("change_pickup_time", kwargs={"subdomain": subdomain, "order_id": order.pk})

    def change(self, order, value):
        return self.client.post(self.url(order), {"pickup_slot": value})

    # ----- it works -----
    def test_scheduled_order_moves_to_the_new_slot(self):
        order = self.make(pickup_time=self.slot)
        response = self.change(order, pickup_slots.slot_value(self.other_slot))
        self.assertRedirects(response, reverse("restaurant_orders", kwargs={"subdomain": "call-bowl"}))
        order.refresh_from_db()
        self.assertEqual(order.pickup_time, self.other_slot)
        self.assertEqual(order.status, "pending")

    def test_asap_order_becomes_scheduled_and_stays_pending(self):
        order = self.make()
        self.change(order, pickup_slots.slot_value(self.slot))
        order.refresh_from_db()
        self.assertEqual(order.pickup_time, self.slot)
        self.assertEqual(order.status, "pending")

    def test_accepted_asap_order_drops_its_promised_time(self):
        order = self.make(status="confirmed", ready_at=timezone.now() + timedelta(minutes=30))
        self.change(order, pickup_slots.slot_value(self.slot))
        order.refresh_from_db()
        self.assertEqual(order.status, "confirmed")
        self.assertEqual(order.pickup_time, self.slot)
        self.assertIsNone(order.ready_at)

    def test_moved_order_goes_to_future_orders_on_the_kitchen_screen(self):
        order = self.make(status="confirmed", ready_at=timezone.now() + timedelta(minutes=30))
        self.change(order, pickup_slots.slot_value(self.slot))
        context = order_views.orders_context(self.r)
        self.assertIn(order, list(context["future"]))
        self.assertNotIn(order, list(context["confirmed"]))

    def test_kitchen_sees_a_confirmation_message(self):
        order = self.make(pickup_time=self.slot)
        response = self.client.post(self.url(order), {"pickup_slot": pickup_slots.slot_value(self.other_slot)}, follow=True)
        self.assertContains(response, f"Order #{order.pk} (Sam): pickup is now")

    def test_items_and_total_do_not_change(self):
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains")
        dish = MenuItem.objects.create(category=cat, name="Rice Bowl", price=Decimal("10.00"))
        order = self.make(pickup_time=self.slot)
        OrderItem.objects.create(order=order, menu_item=dish, quantity=2, unit_price=Decimal("10.00"))
        Order.objects.filter(pk=order.pk).update(total_price=Decimal("20.00"))
        self.change(order, pickup_slots.slot_value(self.other_slot))
        order.refresh_from_db()
        self.assertEqual(order.total_price, Decimal("20.00"))
        self.assertEqual([(i.menu_item_id, i.quantity) for i in order.items.all()], [(dish.pk, 2)])

    # ----- the page -----
    def test_page_shows_the_current_time_and_the_slots(self):
        order = self.make(pickup_time=self.slot)
        response = self.client.get(self.url(order))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Order #%d" % order.pk)
        self.assertContains(response, order_views.clock(self.slot))
        # The current time is ticked, so staff can see it among the buttons.
        self.assertContains(response, f'value="{pickup_slots.slot_value(self.slot)}" data-summary')
        self.assertContains(response, f'value="{pickup_slots.slot_value(self.slot)}" data-summary="{response.context["days"][1]["full"]}')

    def test_page_for_an_accepted_asap_order_shows_the_promise(self):
        ready = timezone.now() + timedelta(minutes=30)
        order = self.make(status="confirmed", ready_at=ready)
        response = self.client.get(self.url(order))
        self.assertContains(response, "promised for " + order_views.clock(ready))

    def test_kitchen_card_has_the_link_only_while_the_order_is_open(self):
        open_orders = [self.make(status="pending"), self.make(status="confirmed", ready_at=timezone.now())]
        ready = self.make(status="ready")
        response = self.client.get(reverse("orders_partial", kwargs={"subdomain": "call-bowl"}))
        for order in open_orders:
            self.assertContains(response, self.url(order))
        self.assertNotContains(response, self.url(ready))

    # ----- the customer sees it -----
    def test_customer_page_gets_the_new_time_when_it_polls(self):
        order = self.make()
        token = order_views.make_order_token(order)
        data_url = reverse("order_status_data", kwargs={"subdomain": "call-bowl", "token": token})
        self.assertEqual(self.client.get(data_url).json()["pickup_note"], "")
        self.change(order, pickup_slots.slot_value(self.slot))
        note = self.client.get(data_url).json()["pickup_note"]
        self.assertIn(order_views.clock(self.slot), note)
        self.assertIn(date_format(timezone.localtime(self.slot), "l, F j"), note)

    def test_customer_page_has_a_hidden_pickup_box_for_asap_orders(self):
        order = self.make()
        token = order_views.make_order_token(order)
        response = self.client.get(reverse("order_status", kwargs={"subdomain": "call-bowl", "token": token}))
        self.assertContains(response, 'id="pickup-box" hidden')

    # ----- refused -----
    def test_ready_and_finished_orders_cannot_be_moved(self):
        for status in ["ready", "collected", "cancelled", "no_show"]:
            order = self.make(status=status, pickup_time=self.slot)
            self.client.get(self.url(order))  # the page itself sends staff back
            self.change(order, pickup_slots.slot_value(self.other_slot))
            order.refresh_from_db()
            self.assertEqual(order.pickup_time, self.slot, status)

    def test_bad_values_are_refused(self):
        now = timezone.localtime()
        too_soon = now + timedelta(minutes=10)
        off_grid = self.slot + timedelta(minutes=15)
        too_far = now + timedelta(days=9)
        for bad in ["", "asap", "tomorrow at 7", "2026-13-40T99:99",
                    too_soon.strftime(pickup_slots.SLOT_FORMAT),
                    timezone.localtime(off_grid).strftime(pickup_slots.SLOT_FORMAT),
                    too_far.strftime(pickup_slots.SLOT_FORMAT)]:
            order = self.make(pickup_time=self.slot)
            response = self.change(order, bad)
            self.assertEqual(response.status_code, 400, bad)
            order.refresh_from_db()
            self.assertEqual(order.pickup_time, self.slot, bad)

    def test_times_outside_opening_hours_are_refused(self):
        self.r.opens_at, self.r.closes_at = clock_time(11, 0), clock_time(21, 0)
        self.r.save()
        tomorrow = timezone.localdate() + timedelta(days=1)
        three_am = timezone.make_aware(dt.combine(tomorrow, clock_time(3, 0)))
        order = self.make()
        response = self.change(order, pickup_slots.slot_value(three_am))
        self.assertContains(response, "closed at that time", status_code=400)
        order.refresh_from_db()
        self.assertIsNone(order.pickup_time)

    def test_staff_of_another_restaurant_cannot_change_it(self):
        other = Restaurant.objects.create(name="Other", subdomain="other")
        order = self.make(restaurant=other)
        # Their own screen, someone else's order: not found.
        self.assertEqual(self.client.post(self.url(order), {"pickup_slot": pickup_slots.slot_value(self.slot)}).status_code, 404)
        # The other restaurant's screen: not allowed.
        self.assertEqual(self.client.post(self.url(order, "other"), {"pickup_slot": pickup_slots.slot_value(self.slot)}).status_code, 403)
        order.refresh_from_db()
        self.assertIsNone(order.pickup_time)

    def test_logged_out_visitor_is_sent_to_login(self):
        order = self.make()
        self.client.logout()
        response = self.change(order, pickup_slots.slot_value(self.slot))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])
        order.refresh_from_db()
        self.assertIsNone(order.pickup_time)

    def test_a_change_made_elsewhere_in_the_meantime_is_not_overwritten(self):
        """If another screen moved the order between reading and saving, this save does nothing."""
        order = self.make(pickup_time=self.slot)
        real_filter = Order.objects.filter

        def sneaky_filter(*args, **kwargs):
            # Just before our conditional update runs, another screen moves the order.
            if "status__in" in kwargs:
                Order.objects.all().filter(pk=order.pk).update(pickup_time=self.slot + timedelta(hours=1))
            return real_filter(*args, **kwargs)

        with mock.patch.object(Order.objects, "filter", side_effect=sneaky_filter):
            response = self.client.post(self.url(order), {"pickup_slot": pickup_slots.slot_value(self.other_slot)}, follow=True)
        self.assertContains(response, "changed on another screen")
        order.refresh_from_db()
        self.assertEqual(order.pickup_time, self.slot + timedelta(hours=1))


class PastOrdersTests(TestCase):
    """Step 5: the menu lists only in-progress orders; finished ones move to "My past orders"."""

    def setUp(self):
        self.restaurant = Restaurant.objects.create(
            name="Green Bowl", subdomain="green-bowl", opens_at=time(0, 0), closes_at=time(0, 0)
        )
        category = MenuCategory.objects.create(restaurant=self.restaurant, name="Mains")
        self.item = MenuItem.objects.create(category=category, name="Crispy Tofu Bowl", price=Decimal("14.75"))
        self.other = Restaurant.objects.create(name="Taco Spot", subdomain="taco-spot")
        other_category = MenuCategory.objects.create(restaurant=self.other, name="Tacos")
        self.other_item = MenuItem.objects.create(category=other_category, name="Fish Taco", price=Decimal("4.00"))

    def make_order(self, restaurant=None, item=None, status="pending", **extra):
        order = Order.objects.create(
            restaurant=restaurant or self.restaurant,
            customer_name="Ada",
            phone_number="555-0100",
            status=status,
            total_price=Decimal("14.75"),
            **extra,
        )
        OrderItem.objects.create(order=order, menu_item=item or self.item, quantity=1, unit_price=Decimal("14.75"))
        return order

    def remember(self, *orders):
        session = self.client.session
        session["placed_orders"] = [o.pk for o in orders]
        session.save()

    def menu(self):
        return self.client.get("/menu/green-bowl/")

    def past(self):
        return self.client.get("/menu/green-bowl/my-orders/")

    def test_menu_shows_only_in_progress_orders(self):
        pending = self.make_order(status="pending")
        confirmed = self.make_order(status="confirmed")
        ready = self.make_order(status="ready")
        finished = [self.make_order(status=s) for s in ("collected", "cancelled", "no_show")]
        self.remember(pending, confirmed, ready, *finished)

        shown = [o["order"].pk for o in self.menu().context["my_orders"]]
        self.assertEqual(sorted(shown), sorted([pending.pk, confirmed.pk, ready.pk]))

    def test_scheduled_order_placed_days_ago_still_on_menu(self):
        # Customers can schedule up to 7 days ahead, so a 3-day-old pending order is still in progress.
        order = self.make_order(status="pending")
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(days=3))
        self.remember(order)
        self.assertEqual([o["order"].pk for o in self.menu().context["my_orders"]], [order.pk])

    def test_past_orders_page_lists_finished_orders_with_items(self):
        collected = self.make_order(status="collected")
        rejected = self.make_order(status="cancelled", rejection_reason="Out of tofu")
        pending = self.make_order(status="pending")
        self.remember(collected, rejected, pending)

        response = self.past()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(sorted(r["order"].pk for r in response.context["rows"]), sorted([collected.pk, rejected.pk]))
        self.assertContains(response, f"Order #{collected.pk}")
        self.assertContains(response, "Crispy Tofu Bowl")
        self.assertContains(response, "$14.75")
        self.assertContains(response, "Not accepted")
        self.assertContains(response, "Out of tofu")
        self.assertNotContains(response, f"Order #{pending.pk}<")

    def test_labels(self):
        cases = {
            "collected": ("collected", "", "Collected"),
            "no_show": ("no_show", "", "Not collected"),
            "customer": ("cancelled", Order.CANCELLED_BY_CUSTOMER, "You cancelled"),
            "kitchen": ("cancelled", "Too busy", "Not accepted"),
        }
        orders = {}
        for key, (status, reason, _) in cases.items():
            orders[key] = self.make_order(status=status, rejection_reason=reason)
        self.remember(*orders.values())
        rows = {r["order"].pk: r for r in self.past().context["rows"]}
        for key, (_, _, label) in cases.items():
            self.assertEqual(rows[orders[key].pk]["label"], label)
        # The customer's own cancel doesn't repeat the stored reason back to them.
        self.assertEqual(rows[orders["customer"].pk]["reason"], "")

    def test_only_this_browsers_orders(self):
        mine = self.make_order(status="collected")
        someone_else = self.make_order(status="collected")
        self.remember(mine)
        rows = self.past().context["rows"]
        self.assertEqual([r["order"].pk for r in rows], [mine.pk])
        self.assertNotIn(someone_else.pk, [r["order"].pk for r in rows])

    def test_only_this_restaurants_orders(self):
        here = self.make_order(status="collected")
        there = self.make_order(restaurant=self.other, item=self.other_item, status="collected")
        self.remember(here, there)

        rows = self.past().context["rows"]
        self.assertEqual([r["order"].pk for r in rows], [here.pk])
        other_rows = self.client.get("/menu/taco-spot/my-orders/").context["rows"]
        self.assertEqual([r["order"].pk for r in other_rows], [there.pk])

    def test_new_browser_sees_empty_page(self):
        self.make_order(status="collected")
        response = self.past()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["rows"], [])
        self.assertContains(response, "No past orders yet")

    def test_newest_first(self):
        older = self.make_order(status="collected")
        newer = self.make_order(status="collected")
        Order.objects.filter(pk=older.pk).update(created_at=timezone.now() - timedelta(days=5))
        self.remember(older, newer)
        self.assertEqual([r["order"].pk for r in self.past().context["rows"]], [newer.pk, older.pk])

    def test_menu_link_only_when_there_are_past_orders(self):
        order = self.make_order(status="pending")
        self.remember(order)
        self.assertNotContains(self.menu(), "My past orders")
        Order.objects.filter(pk=order.pk).update(status="collected")
        self.assertContains(self.menu(), "My past orders")

    def test_checkout_remembers_more_than_ten_orders(self):
        for n in range(12):
            self.client.post("/menu/green-bowl/add/", {"item_id": self.item.pk, "quantity": 1})
            # A new address each time and each order collected straight away, so the
            # fake-order limits (3 waiting per browser, 10 per address) don't kick in.
            self.client.post("/menu/green-bowl/checkout/", {
                "customer_name": "Ada", "phone_number": "313-555-0100", "pickup_mode": "asap",
            }, REMOTE_ADDR=f"10.0.1.{n}")
            Order.objects.update(status="collected")
        self.assertEqual(Order.objects.filter(restaurant=self.restaurant).count(), 12)
        self.assertEqual(len(self.past().context["rows"]), 12)


class LanguageTests(TestCase):
    """Arabic and English on the customer menu page."""

    def setUp(self):
        # Open 24 hours, so the "Open now" chip shows whatever time the tests run.
        self.en = Restaurant.objects.create(arabic_enabled=True, name="Green Bowl", subdomain="green", opens_at=time(0, 0), closes_at=time(0, 0))
        self.ar = Restaurant.objects.create(
            arabic_enabled=True, name="Bait Al Yemen", subdomain="yemen", opens_at=time(0, 0), closes_at=time(0, 0), default_language="ar"
        )
        cat = MenuCategory.objects.create(restaurant=self.ar, name="Mains", sort_order=1)
        self.item = MenuItem.objects.create(category=cat, name="Mandi", price=Decimal("15.00"))

    def test_english_restaurant_shows_english_left_to_right(self):
        response = self.client.get("/menu/green/")
        self.assertContains(response, '<html lang="en" dir="ltr">')
        self.assertContains(response, "Open now")
        self.assertContains(response, 'value="ar"')  # the switch offers Arabic
        self.assertEqual(response["Content-Language"], "en")

    def test_arabic_address_shows_arabic_right_to_left(self):
        response = self.client.get("/ar/menu/yemen/")
        self.assertContains(response, '<html lang="ar" dir="rtl">')
        self.assertContains(response, "مفتوح الآن")
        self.assertNotContains(response, "Open now")
        self.assertContains(response, 'value="en"')  # the switch offers English
        self.assertEqual(response["Content-Language"], "ar")

    def test_arabic_address_works_for_an_english_restaurant_too(self):
        self.assertContains(self.client.get("/ar/menu/green/"), 'dir="rtl"')

    def test_arabic_default_restaurant_redirects_to_arabic_address(self):
        response = self.client.get("/menu/yemen/")
        self.assertRedirects(response, "/ar/menu/yemen/")

    def test_customer_choice_beats_restaurant_default(self):
        self.client.cookies["django_language"] = "en"
        response = self.client.get("/menu/yemen/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'dir="ltr"')
        self.assertContains(response, "Open now")

    def test_arabic_choice_redirects_english_address(self):
        self.client.cookies["django_language"] = "ar"
        self.assertRedirects(self.client.get("/menu/green/cart/"), "/ar/menu/green/cart/")

    def test_unknown_cookie_value_falls_back_to_restaurant_default(self):
        self.client.cookies["django_language"] = "xx"
        self.assertRedirects(self.client.get("/menu/yemen/"), "/ar/menu/yemen/")

    def test_switch_button_points_at_the_other_address(self):
        english = self.client.get("/menu/green/")
        self.assertContains(english, 'name="next" value="/ar/menu/green/"')
        arabic = self.client.get("/ar/menu/green/")
        self.assertContains(arabic, 'name="next" value="/menu/green/"')

    def test_switch_button_saves_choice_and_opens_the_other_address(self):
        response = self.client.post("/i18n/setlang/", {"language": "ar", "next": "/ar/menu/green/"})
        self.assertRedirects(response, "/ar/menu/green/", fetch_redirect_response=False)
        self.assertEqual(self.client.cookies["django_language"].value, "ar")
        response = self.client.post("/i18n/setlang/", {"language": "en", "next": "/menu/yemen/"})
        self.assertRedirects(response, "/menu/yemen/", fetch_redirect_response=False)
        self.assertContains(self.client.get("/menu/yemen/"), 'dir="ltr"')

    def test_menu_tells_search_engines_about_both_versions(self):
        response = self.client.get("/menu/green/")
        self.assertContains(response, '<link rel="alternate" hreflang="en" href="http://testserver/menu/green/">')
        self.assertContains(response, '<link rel="alternate" hreflang="ar" href="http://testserver/ar/menu/green/">')

    def test_kitchen_pages_have_no_arabic_address(self):
        self.assertEqual(self.client.get("/ar/menu/yemen/orders/").status_code, 404)
        self.assertEqual(self.client.get("/ar/staff/").status_code, 404)

    def test_links_on_an_arabic_page_stay_arabic(self):
        response = self.client.get("/ar/menu/yemen/")
        self.assertContains(response, 'href="/ar/menu/yemen/cart/"')
        self.assertContains(response, 'href="/ar/menu/yemen/find-order/"')

    def test_cart_bar_uses_arabic_plural_forms(self):
        url = "/ar/menu/yemen/cart/set/"
        two = self.client.post(url, {"item_id": self.item.pk, "quantity": 2}).json()
        self.assertEqual(two["summary"], "صنفان · \u2066$30.00\u2069")
        three = self.client.post(url, {"item_id": self.item.pk, "quantity": 3}).json()
        self.assertEqual(three["summary"], "3 أصناف · \u2066$45.00\u2069")
        self.assertContains(self.client.get("/ar/menu/yemen/"), "3 أصناف · \u2066$45.00\u2069")

    def test_english_cart_bar(self):
        self.client.cookies["django_language"] = "en"
        data = self.client.post("/menu/yemen/cart/set/", {"item_id": self.item.pk, "quantity": 1}).json()
        self.assertEqual(data["summary"], "1 item · \u2066$15.00\u2069")

    def test_closed_notice_is_translated(self):
        self.ar.ordering_status = "closed"
        self.ar.save()
        response = self.client.get("/ar/menu/yemen/")
        self.assertContains(response, "مغلق")
        self.assertContains(response, "المطعم مغلق لبقية اليوم")

    def test_arabic_page_does_not_leak_into_the_next_request(self):
        from django.utils import translation
        self.client.get("/ar/menu/yemen/")
        self.assertEqual(translation.get_language(), "en")
        self.assertContains(self.client.get("/login/"), 'lang="en"')


class ArabicCustomerPagesTests(TestCase):
    """Every customer page follows the language; the kitchen stays in English."""

    def setUp(self):
        # Arabic by default, open 24 hours so ASAP works at any time of day.
        self.r = Restaurant.objects.create(
            arabic_enabled=True, name="Bait Al Yemen", subdomain="yemen", opens_at=time(0, 0), closes_at=time(0, 0),
            default_language="ar", phone="(313) 555-0123",
        )
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains", sort_order=1)
        self.item = MenuItem.objects.create(category=cat, name="Mandi", price=Decimal("15.00"))
        self.order = Order.objects.create(restaurant=self.r, customer_name="Sam", phone_number="3135550000")
        self.token = order_views.make_order_token(self.order)

    def add_to_cart(self):
        self.client.post("/ar/menu/yemen/cart/set/", {"item_id": self.item.pk, "quantity": 2})

    def test_cart_page(self):
        self.assertContains(self.client.get("/ar/menu/yemen/cart/"), "سلتك فارغة")
        self.add_to_cart()
        r = self.client.get("/ar/menu/yemen/cart/")
        self.assertContains(r, 'dir="rtl"')
        self.assertContains(r, "متابعة الطلب")
        self.assertContains(r, "$15.00 للواحد")
        # Prices keep a decimal point: Arabic number formatting would show "$30,00".
        self.assertContains(r, "$30.00")
        self.assertNotContains(r, "$30,00")

    def test_checkout_page_and_arabic_form_errors(self):
        self.add_to_cart()
        r = self.client.get("/ar/menu/yemen/checkout/")
        self.assertContains(r, 'dir="rtl"')
        self.assertContains(r, "في أقرب وقت")
        self.assertContains(r, "اسمك")
        r = self.client.post("/ar/menu/yemen/checkout/", {"customer_name": "Sam", "phone_number": "12", "pickup_mode": "asap"})
        self.assertContains(r, "يرجى إدخال رقم هاتف أمريكي من 10 أرقام")

    def test_order_status_page_and_live_updates(self):
        r = self.client.get(f"/ar/menu/yemen/order/{self.token}/")
        self.assertContains(r, 'dir="rtl"')
        self.assertContains(r, "تم استلام الطلب")
        data = self.client.get(f"/ar/menu/yemen/order/{self.token}/data/").json()
        self.assertEqual(data["title"], "تم استلام الطلب")
        self.assertEqual(data["status"], "pending")  # the code the page checks stays English

    def test_ready_time_note_in_arabic(self):
        Order.objects.filter(pk=self.order.pk).update(status="confirmed", ready_at=timezone.now() + timedelta(minutes=30))
        data = self.client.get(f"/ar/menu/yemen/order/{self.token}/data/").json()
        self.assertTrue(data["ready_note"].startswith("جاهز تقريبًا الساعة"))

    def test_too_late_to_cancel_message_in_arabic(self):
        Order.objects.filter(pk=self.order.pk).update(status="confirmed")
        r = self.client.post(f"/ar/menu/yemen/order/{self.token}/cancel/", follow=True)
        self.assertContains(r, "فات وقت الإلغاء")

    def test_find_order_error_in_arabic(self):
        r = self.client.post("/ar/menu/yemen/find-order/", {"phone_number": "3135559999"})
        self.assertContains(r, "لم نعثر على طلب")

    def test_past_orders_page(self):
        Order.objects.filter(pk=self.order.pk).update(status="collected")
        session = self.client.session
        session["placed_orders"] = [self.order.pk]
        session.save()
        r = self.client.get("/ar/menu/yemen/my-orders/")
        self.assertContains(r, 'dir="rtl"')
        self.assertContains(r, "تم الاستلام")

    def test_english_choice_on_every_page(self):
        self.client.cookies["django_language"] = "en"
        self.assertContains(self.client.get(f"/menu/yemen/order/{self.token}/"), "Order received")
        self.assertContains(self.client.get("/menu/yemen/cart/"), "Your cart is empty.")

    def test_kitchen_screen_stays_english(self):
        User = get_user_model()
        cook = User.objects.create_user("cook", password="pw12345!")
        StaffProfile.objects.create(user=cook, restaurant=self.r)
        self.client.force_login(cook)
        self.client.cookies["django_language"] = "ar"
        r = self.client.get("/menu/yemen/orders/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '<html lang="en" dir="ltr">')
        self.assertNotContains(r, "تم استلام الطلب")


class ArabicMenuTextTests(TestCase):
    """Optional Arabic dish names, descriptions, category names and tagline."""

    def setUp(self):
        self.r = Restaurant.objects.create(
            arabic_enabled=True, name="Bait Al Yemen", subdomain="yemen", opens_at=time(0, 0), closes_at=time(0, 0),
            default_language="ar", tagline="Yemeni food", tagline_ar="أكل يمني أصيل",
        )
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains", name_ar="الأطباق الرئيسية", sort_order=1)
        self.mandi = MenuItem.objects.create(
            category=cat, name="Lamb Mandi", name_ar="مندي لحم",
            description="Slow-cooked lamb", description_ar="لحم مطهو على نار هادئة", price=Decimal("18.50"),
        )
        # No Arabic filled in: falls back to English.
        self.tea = MenuItem.objects.create(category=cat, name="Adeni Tea", description="Milk tea", price=Decimal("3.00"))

    def test_arabic_menu_shows_arabic_text_and_falls_back_to_english(self):
        r = self.client.get("/ar/menu/yemen/")
        for text in ["أكل يمني أصيل", "الأطباق الرئيسية", "مندي لحم", "لحم مطهو على نار هادئة", "Adeni Tea", "Milk tea"]:
            self.assertContains(r, text)
        self.assertNotContains(r, "Lamb Mandi")

    def test_english_menu_ignores_arabic_text(self):
        self.client.cookies["django_language"] = "en"
        r = self.client.get("/menu/yemen/")
        for text in ["Yemeni food", "Mains", "Lamb Mandi", "Slow-cooked lamb"]:
            self.assertContains(r, text)
        self.assertNotContains(r, "مندي لحم")

    def test_cart_checkout_and_status_use_arabic_names(self):
        self.client.post("/ar/menu/yemen/cart/set/", {"item_id": self.mandi.pk, "quantity": 1})
        self.assertContains(self.client.get("/ar/menu/yemen/cart/"), "مندي لحم")
        self.assertContains(self.client.get("/ar/menu/yemen/checkout/"), "مندي لحم")
        order = Order.objects.create(restaurant=self.r, customer_name="Sam", phone_number="3135550000")
        OrderItem.objects.create(order=order, menu_item=self.mandi, quantity=1, unit_price=self.mandi.price)
        token = order_views.make_order_token(order)
        self.assertContains(self.client.get(f"/ar/menu/yemen/order/{token}/"), "مندي لحم")

    def test_kitchen_keeps_the_english_name(self):
        User = get_user_model()
        cook = User.objects.create_user("cook", password="pw12345!")
        StaffProfile.objects.create(user=cook, restaurant=self.r)
        order = Order.objects.create(restaurant=self.r, customer_name="Sam", phone_number="3135550000")
        OrderItem.objects.create(order=order, menu_item=self.mandi, quantity=1, unit_price=self.mandi.price)
        self.client.force_login(cook)
        self.client.cookies["django_language"] = "ar"
        r = self.client.get("/menu/yemen/orders/")
        self.assertContains(r, "Lamb Mandi")
        self.assertNotContains(r, "مندي لحم")

    def test_admin_shows_arabic_boxes_right_to_left(self):
        User = get_user_model()
        boss = User.objects.create_superuser("boss", password="pw12345!")
        self.client.force_login(boss)
        r = self.client.get(reverse("admin:ordering_menuitem_change", args=[self.mandi.pk]))
        self.assertContains(r, 'name="name_ar"')
        self.assertContains(r, 'dir="rtl"')


class ArabicImportTests(TestCase):
    """Optional Arabic columns in the menu spreadsheet."""

    def setUp(self):
        User = get_user_model()
        self.a = Restaurant.objects.create(arabic_enabled=True, name="A", subdomain="a")
        self.owner = User.objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
        self.client.force_login(self.owner)

    def upload(self, text):
        from django.core.files.uploadedfile import SimpleUploadedFile
        f = SimpleUploadedFile("menu.csv", text.encode("utf-8"), content_type="text/csv")
        r = self.client.post(reverse("import_upload", kwargs={"subdomain": "a"}), {"file": f})
        self.assertEqual(r.status_code, 302, r.content[:500])
        return MenuImport.objects.latest("pk")

    def confirm(self, draft):
        """Press "Confirm import" with the rows exactly as the review page shows them."""
        page = self.client.get(reverse("import_review", kwargs={"subdomain": "a", "pk": draft.pk}))
        data = {"action": "confirm", "count": page.context["count"]}
        for r in page.context["rows"]:
            i = r["i"]
            for f in ("category", "name", "description", "price", "category_ar", "name_ar", "description_ar"):
                data[f"{f}_{i}"] = r[f]
            data[f"available_{i}"] = "on"
        return self.client.post(reverse("import_review", kwargs={"subdomain": "a", "pk": draft.pk}), data)

    def test_arabic_columns_are_read_with_different_titles(self):
        from . import menu_import
        for header in ["name_ar", "Name (Arabic)", "arabic name", "الاسم بالعربي"]:
            rows = menu_import.read_rows(f"name,price,{header}\nSoup,4,شوربة\n".encode(), "m.csv")
            self.assertEqual(rows[0]["name_ar"], "شوربة", header)
            self.assertEqual(rows[0]["name"], "Soup")

    def test_file_without_arabic_columns_still_works(self):
        draft = self.upload("category,name,description,price\nMains,Soup,,4.5\n")
        self.assertEqual(draft.rows[0]["name_ar"], "")
        self.confirm(draft)
        self.assertEqual(MenuItem.objects.get(name="Soup").name_ar, "")

    def test_import_saves_arabic_text(self):
        draft = self.upload(
            "category,name,description,price,category (arabic),name (arabic),description (arabic)\n"
            "Mains,Mandi,Lamb and rice,18,الأطباق الرئيسية,مندي,لحم مع رز\n"
        )
        review = self.client.get(reverse("import_review", kwargs={"subdomain": "a", "pk": draft.pk}))
        self.assertContains(review, 'value="مندي"')
        self.confirm(draft)
        item = MenuItem.objects.get(name="Mandi")
        self.assertEqual((item.name_ar, item.description_ar), ("مندي", "لحم مع رز"))
        self.assertEqual(item.category.name_ar, "الأطباق الرئيسية")

    def test_blank_arabic_cell_keeps_saved_arabic(self):
        cat = MenuCategory.objects.create(restaurant=self.a, name="Mains", name_ar="رئيسية")
        MenuItem.objects.create(category=cat, name="Mandi", name_ar="مندي", price=Decimal("15"))
        draft = self.upload("category,name,price,name (arabic)\nMains,Mandi,18,\n")
        self.confirm(draft)
        item = MenuItem.objects.get(name="Mandi")
        self.assertEqual(item.price, Decimal("18.00"))
        self.assertEqual(item.name_ar, "مندي")
        self.assertEqual(item.category.name_ar, "رئيسية")

    def test_template_has_arabic_columns(self):
        r = self.client.get(reverse("import_template", kwargs={"subdomain": "a"}))
        first_line = r.content.decode("utf-8-sig").splitlines()[0]
        self.assertIn("name (arabic)", first_line)


class LogoutTests(TestCase):
    """The Log out button lands on the login page with a note; typing /logout/ shows a page."""

    def setUp(self):
        self.user = get_user_model().objects.create_user("cook", password="pw-12345")

    def test_log_out_button_goes_to_login_with_note(self):
        self.client.force_login(self.user)
        r = self.client.post(reverse("logout"), follow=True)
        self.assertRedirects(r, reverse("login"))
        self.assertContains(r, "You&#x27;ve logged out.")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_typing_logout_address_shows_page_and_keeps_you_logged_in(self):
        self.client.force_login(self.user)
        r = self.client.get(reverse("logout"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Log out")
        self.assertContains(r, "cook")
        self.assertIn("_auth_user_id", self.client.session)

    def test_logout_address_when_already_logged_out_goes_to_login(self):
        r = self.client.get(reverse("logout"))
        self.assertRedirects(r, reverse("login"))

    def test_note_shows_only_once(self):
        self.client.force_login(self.user)
        self.client.post(reverse("logout"))
        self.client.get(reverse("login"))
        r = self.client.get(reverse("login"))
        self.assertNotContains(r, "logged out")


class FriendlyErrorPageTests(TestCase):
    """Not found / not allowed pages always offer a way back (tests run with DEBUG = False)."""

    def setUp(self):
        User = get_user_model()
        self.a = Restaurant.objects.create(arabic_enabled=True, name="A", subdomain="a")
        self.b = Restaurant.objects.create(arabic_enabled=True, name="B", subdomain="b")
        self.staff_a = User.objects.create_user("staff_a", password="pw12345!")
        StaffProfile.objects.create(user=self.staff_a, restaurant=self.a)

    def test_customer_404_links_back_to_menu(self):
        r = self.client.get("/menu/a/order/not-a-real-token/")
        self.assertEqual(r.status_code, 404)
        self.assertContains(r, "Page not found", status_code=404)
        self.assertContains(r, 'href="/menu/a/"', status_code=404)

    def test_arabic_customer_404_is_in_arabic(self):
        r = self.client.get("/ar/menu/a/order/not-a-real-token/")
        self.assertContains(r, "الصفحة غير موجودة", status_code=404)
        self.assertContains(r, 'dir="rtl"', status_code=404)
        self.assertContains(r, "العودة إلى القائمة", status_code=404)

    def test_unknown_restaurant_404_has_no_broken_link(self):
        r = self.client.get("/menu/no-such-place/")
        self.assertContains(r, "Page not found", status_code=404)
        self.assertNotContains(r, "Back to the menu", status_code=404)

    def test_staff_404_links_to_orders(self):
        self.client.force_login(self.staff_a)
        r = self.client.get("/menu/a/orders/99999/pickup-time/")
        self.assertContains(r, "Back to orders", status_code=404)
        self.assertContains(r, 'href="/staff/"', status_code=404)

    def test_other_restaurant_403_offers_way_back_and_log_out(self):
        self.client.force_login(self.staff_a)
        r = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "b"}))
        self.assertContains(r, "You can't open this page", status_code=403)
        self.assertContains(r, "Go to my orders", status_code=403)
        self.assertContains(r, reverse("logout"), status_code=403)

    def test_500_page_renders(self):
        from django.test import RequestFactory
        from .errors import server_error
        r = server_error(RequestFactory().get("/menu/a/"))
        self.assertEqual(r.status_code, 500)
        self.assertIn(b"Something went wrong", r.content)

    def test_expired_form_shows_try_again_page(self):
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        r = client.post("/ar/menu/a/cart/update/", {})
        self.assertContains(r, "يُرجى المحاولة مرة أخرى", status_code=403)
        r = client.post("/menu/a/cart/update/", {})
        self.assertContains(r, "Please try again", status_code=403)


# ---- Owner menu page: add and edit dishes ----

class OwnerDishEditTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(MEDIA_ROOT=tmp.name)
        override.enable()
        self.addCleanup(override.disable)

        User = get_user_model()
        self.a = Restaurant.objects.create(arabic_enabled=True, name="A", subdomain="a")
        self.b = Restaurant.objects.create(arabic_enabled=True, name="B", subdomain="b")
        self.mains = MenuCategory.objects.create(restaurant=self.a, name="Mains", sort_order=1)
        self.drinks = MenuCategory.objects.create(restaurant=self.a, name="Drinks", sort_order=2)
        self.other_cat = MenuCategory.objects.create(restaurant=self.b, name="B mains")
        self.item = MenuItem.objects.create(category=self.mains, name="Soup", price="4.00")
        self.other_item = MenuItem.objects.create(category=self.other_cat, name="Stew", price="6.00")
        self.owner = User.objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)

    def menu_page(self):
        return reverse("menu_availability", kwargs={"subdomain": "a"})

    def edit_url(self, pk, sub="a"):
        return reverse("dish_edit", kwargs={"subdomain": sub, "pk": pk})

    def add_url(self, sub="a"):
        return reverse("dish_add", kwargs={"subdomain": sub})

    def form_data(self, **changes):
        data = {"name": "Soup", "category": self.mains.pk, "price": "4.00", "description": "",
                "name_ar": "", "description_ar": "", "available": "on"}
        data.update(changes)
        return data

    # Who can do what

    def test_owner_sees_edit_and_add_buttons(self):
        self.client.force_login(self.owner)
        r = self.client.get(self.menu_page())
        self.assertContains(r, self.edit_url(self.item.pk))
        self.assertContains(r, self.add_url())

    def test_kitchen_staff_page_has_no_edit_buttons(self):
        self.client.force_login(self.kitchen)
        r = self.client.get(self.menu_page())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Soup")
        self.assertNotContains(r, self.edit_url(self.item.pk))
        self.assertNotContains(r, self.add_url())

    def test_kitchen_staff_cannot_open_or_post_edit(self):
        self.client.force_login(self.kitchen)
        self.assertEqual(self.client.get(self.edit_url(self.item.pk)).status_code, 403)
        r = self.client.post(self.edit_url(self.item.pk), self.form_data(price="0.01"))
        self.assertEqual(r.status_code, 403)
        self.item.refresh_from_db()
        self.assertEqual(self.item.price, Decimal("4.00"))

    def test_kitchen_staff_cannot_add(self):
        self.client.force_login(self.kitchen)
        self.assertEqual(self.client.post(self.add_url(), self.form_data(name="New")).status_code, 403)
        self.assertFalse(MenuItem.objects.filter(name="New").exists())

    def test_anonymous_goes_to_login(self):
        self.assertEqual(self.client.get(self.edit_url(self.item.pk)).status_code, 302)

    def test_owner_cannot_edit_another_restaurants_dish(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.edit_url(self.other_item.pk)).status_code, 404)
        r = self.client.post(self.edit_url(self.other_item.pk), self.form_data(name="Hacked"))
        self.assertEqual(r.status_code, 404)
        self.other_item.refresh_from_db()
        self.assertEqual(self.other_item.name, "Stew")

    def test_owner_cannot_open_another_restaurants_pages(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.edit_url(self.other_item.pk, "b")).status_code, 403)
        self.assertEqual(self.client.get(self.add_url("b")).status_code, 403)

    # Editing

    def test_edit_saves_all_fields(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.edit_url(self.item.pk), self.form_data(
            name="Lentil Soup", category=self.drinks.pk, price="5.25", description="Warm",
            name_ar="شوربة عدس", description_ar="ساخنة", available="",
        ))
        self.assertRedirects(r, self.menu_page() + f"#item-{self.item.pk}", fetch_redirect_response=False)
        self.item.refresh_from_db()
        self.assertEqual(self.item.name, "Lentil Soup")
        self.assertEqual(self.item.category, self.drinks)
        self.assertEqual(self.item.price, Decimal("5.25"))
        self.assertEqual(self.item.description, "Warm")
        self.assertEqual(self.item.name_ar, "شوربة عدس")
        self.assertEqual(self.item.description_ar, "ساخنة")
        self.assertFalse(self.item.available)

    def test_cannot_move_dish_into_another_restaurants_category(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.edit_url(self.item.pk), self.form_data(category=self.other_cat.pk))
        self.assertEqual(r.status_code, 200)  # form shown again with an error
        self.item.refresh_from_db()
        self.assertEqual(self.item.category, self.mains)

    def test_category_choices_are_only_this_restaurants(self):
        self.client.force_login(self.owner)
        r = self.client.get(self.edit_url(self.item.pk))
        self.assertContains(r, "Drinks")
        self.assertNotContains(r, "B mains")

    def test_negative_or_missing_price_is_refused(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.edit_url(self.item.pk), self.form_data(price="-1"))
        self.assertContains(r, "can&#x27;t be below zero")
        r = self.client.post(self.edit_url(self.item.pk), self.form_data(price="", name=""))
        self.assertContains(r, "Please fix the items marked in red")
        self.item.refresh_from_db()
        self.assertEqual(self.item.price, Decimal("4.00"))
        self.assertEqual(self.item.name, "Soup")

    # Photos

    def test_upload_photo_then_replace_then_remove(self):
        self.client.force_login(self.owner)
        self.client.post(self.edit_url(self.item.pk), self.form_data(photo=png_upload("one.png")))
        self.item.refresh_from_db()
        first = self.item.photo.name
        self.assertTrue(first)
        storage = self.item.photo.storage

        self.client.post(self.edit_url(self.item.pk), self.form_data(photo=png_upload("two.png")))
        self.item.refresh_from_db()
        self.assertTrue(self.item.photo)
        self.assertNotEqual(self.item.photo.name, first)
        self.assertFalse(storage.exists(first))  # old file cleaned up

        second = self.item.photo.name
        self.client.post(self.edit_url(self.item.pk), self.form_data(remove_photo="on"))
        self.item.refresh_from_db()
        self.assertFalse(self.item.photo)
        self.assertFalse(storage.exists(second))

    def test_saving_without_new_photo_keeps_photo(self):
        self.client.force_login(self.owner)
        self.client.post(self.edit_url(self.item.pk), self.form_data(photo=png_upload()))
        self.item.refresh_from_db()
        photo = self.item.photo.name
        self.client.post(self.edit_url(self.item.pk), self.form_data(name="Better Soup"))
        self.item.refresh_from_db()
        self.assertEqual(self.item.photo.name, photo)
        self.assertTrue(self.item.photo.storage.exists(photo))

    def test_non_image_photo_is_refused(self):
        self.client.force_login(self.owner)
        bad = SimpleUploadedFile("dish.png", b"not an image", content_type="image/png")
        r = self.client.post(self.edit_url(self.item.pk), self.form_data(photo=bad, name="Changed"))
        self.assertEqual(r.status_code, 200)
        self.item.refresh_from_db()
        self.assertFalse(self.item.photo)
        self.assertEqual(self.item.name, "Soup")  # nothing saved when something is wrong

    # Adding

    def test_owner_adds_dish(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.add_url(), self.form_data(name="Mint Tea", category=self.drinks.pk, price="2.50"))
        dish = MenuItem.objects.get(name="Mint Tea")
        self.assertRedirects(r, self.menu_page() + f"#item-{dish.pk}", fetch_redirect_response=False)
        self.assertEqual(dish.category, self.drinks)
        self.assertEqual(dish.price, Decimal("2.50"))
        self.assertTrue(dish.available)

    def test_add_link_preselects_category(self):
        self.client.force_login(self.owner)
        r = self.client.get(self.add_url() + f"?category={self.drinks.pk}")
        self.assertEqual(r.context["form"].initial.get("category"), self.drinks.pk)

    def test_add_with_no_categories_sends_owner_back(self):
        MenuCategory.objects.filter(restaurant=self.a).delete()
        self.client.force_login(self.owner)
        r = self.client.get(self.add_url())
        self.assertRedirects(r, reverse("category_add", kwargs={"subdomain": "a"}), fetch_redirect_response=False)

    def test_new_dish_shows_on_customer_menu(self):
        self.client.force_login(self.owner)
        self.client.post(self.add_url(), self.form_data(name="Mint Tea", category=self.drinks.pk))
        self.client.logout()
        self.assertContains(self.client.get("/menu/a/"), "Mint Tea")


class SuperuserLoginTests(TestCase):
    """A superuser logging in lands on orders, not the Django admin."""

    def setUp(self):
        self.boss = get_user_model().objects.create_superuser("boss", password="pw12345!")

    def test_one_restaurant_goes_straight_to_its_orders(self):
        Restaurant.objects.create(name="A", subdomain="a")
        self.client.force_login(self.boss)
        r = self.client.get(reverse("staff_home"))
        self.assertRedirects(r, reverse("restaurant_orders", kwargs={"subdomain": "a"}))

    def test_several_restaurants_shows_picker(self):
        Restaurant.objects.create(name="A", subdomain="a")
        Restaurant.objects.create(name="B", subdomain="b")
        self.client.force_login(self.boss)
        r = self.client.get(reverse("staff_home"))
        self.assertContains(r, "Pick a restaurant")
        self.assertContains(r, reverse("restaurant_orders", kwargs={"subdomain": "a"}))
        self.assertContains(r, reverse("restaurant_orders", kwargs={"subdomain": "b"}))
        self.assertContains(r, reverse("admin:index"))

    def test_login_form_lands_on_orders(self):
        Restaurant.objects.create(name="A", subdomain="a")
        r = self.client.post(reverse("login"), {"username": "boss", "password": "pw12345!"}, follow=True)
        self.assertEqual(r.redirect_chain[-1][0], reverse("restaurant_orders", kwargs={"subdomain": "a"}))


class ArabicSwitchTests(TestCase):
    """Arabic is an add-on: only a superuser turns it on, per restaurant."""

    def setUp(self):
        call_command("setup_owner_group")
        User = get_user_model()
        # Arabic off (the default), even though Arabic text and an Arabic default exist.
        self.r = Restaurant.objects.create(
            name="Green Bowl", subdomain="green", opens_at=time(0, 0), closes_at=time(0, 0), default_language="ar",
        )
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains", name_ar="رئيسية", sort_order=1)
        self.item = MenuItem.objects.create(category=cat, name="Soup", name_ar="شوربة", price=Decimal("4.00"))
        self.owner = User.objects.create_user("owner", password="pw12345!", is_staff=True)
        self.owner.groups.add(Group.objects.get(name="Restaurant owner"))
        StaffProfile.objects.create(user=self.owner, restaurant=self.r, role="owner")
        self.boss = User.objects.create_superuser("boss", password="pw12345!")

    def test_new_restaurants_start_without_arabic(self):
        self.assertFalse(Restaurant.objects.create(name="New", subdomain="new").arabic_enabled)

    def test_menu_is_english_only_with_no_language_button(self):
        r = self.client.get("/menu/green/")  # no redirect, despite the Arabic default
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'dir="ltr"')
        self.assertContains(r, "Soup")
        self.assertNotContains(r, "شوربة")
        self.assertNotContains(r, 'name="language"')  # no English / العربية button
        self.assertNotContains(r, "hreflang")

    def test_arabic_address_goes_to_english(self):
        self.assertRedirects(self.client.get("/ar/menu/green/cart/"), "/menu/green/cart/")

    def test_arabic_cookie_is_ignored(self):
        self.client.cookies["django_language"] = "ar"
        r = self.client.get("/menu/green/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Open now")

    def test_form_post_to_arabic_address_answers_in_english(self):
        data = self.client.post("/ar/menu/green/cart/set/", {"item_id": self.item.pk, "quantity": 2}).json()
        self.assertEqual(data["summary"], "2 items · ⁦$8.00⁩")

    def test_turning_arabic_on_brings_it_back(self):
        self.r.arabic_enabled = True
        self.r.save()
        self.assertRedirects(self.client.get("/menu/green/"), "/ar/menu/green/")
        self.assertContains(self.client.get("/ar/menu/green/"), "شوربة")

    def test_owner_dish_form_has_no_arabic_boxes_and_keeps_saved_arabic(self):
        self.client.force_login(self.owner)
        url = reverse("dish_edit", kwargs={"subdomain": "green", "pk": self.item.pk})
        self.assertNotContains(self.client.get(url), 'name="name_ar"')
        self.client.post(url, {"name": "Lentil Soup", "category": self.item.category_id, "price": "4.50",
                               "description": "", "available": "on", "name_ar": "hacked"})
        self.item.refresh_from_db()
        self.assertEqual(self.item.name, "Lentil Soup")
        self.assertEqual(self.item.name_ar, "شوربة")

    def test_owner_cannot_switch_arabic_on_in_the_admin(self):
        self.client.force_login(self.owner)
        url = reverse("admin:ordering_restaurant_change", args=[self.r.pk])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'name="arabic_enabled"')  # shown, but not as a box they can tick
        self.assertNotContains(page, 'name="tagline_ar"')
        self.client.post(url, {"name": "Green Bowl", "theme_color": "#0e6b57", "ordering_status": "open",
                               "opens_at": "00:00", "closes_at": "00:00", "arabic_enabled": "on", "default_language": "ar"})
        self.r.refresh_from_db()
        self.assertFalse(self.r.arabic_enabled)

    def test_owner_category_form_has_no_arabic_box(self):
        self.client.force_login(self.owner)
        url = reverse("category_edit", kwargs={"subdomain": "green", "pk": self.item.category_id})
        self.assertNotContains(self.client.get(url), 'name="name_ar"')
        self.client.post(url, {"name": "Main dishes", "name_ar": "hacked"})
        cat = MenuCategory.objects.get(pk=self.item.category_id)
        self.assertEqual((cat.name, cat.name_ar), ("Main dishes", "رئيسية"))

    def test_owner_settings_page_has_no_arabic_choices(self):
        self.client.force_login(self.owner)
        url = reverse("restaurant_settings", kwargs={"subdomain": "green"})
        page = self.client.get(url)
        self.assertNotContains(page, 'name="tagline_ar"')
        self.assertNotContains(page, 'name="default_language"')
        self.client.post(url, {"name": self.r.name, "theme_color": "#0e6b57",
                               **week_data("09:00", "17:00"), "tagline": "Fresh",
                               "tagline_ar": "hacked", "default_language": "en"})
        self.r.refresh_from_db()
        self.assertEqual(self.r.tagline, "Fresh")
        self.assertEqual(self.r.default_language, "ar")  # unchanged
        self.assertEqual(self.r.tagline_ar, "")

    def test_owner_admin_item_page_has_no_arabic_boxes(self):
        self.client.force_login(self.owner)
        page = self.client.get(reverse("admin:ordering_menuitem_change", args=[self.item.pk]))
        self.assertNotContains(page, 'name="name_ar"')
        page = self.client.get(reverse("admin:ordering_menucategory_change", args=[self.item.category_id]))
        self.assertNotContains(page, 'name="name_ar"')

    def test_superuser_can_switch_arabic_on(self):
        self.client.force_login(self.boss)
        url = reverse("admin:ordering_restaurant_change", args=[self.r.pk])
        page = self.client.get(url)
        self.assertContains(page, 'name="arabic_enabled"')
        form = page.context["adminform"].form
        data = {k: v for k, v in form.initial.items() if v is not None and k not in ("logo", "cover_image")}
        data.update({"arabic_enabled": "on", "opens_at": "00:00", "closes_at": "00:00"})
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302, r.context["adminform"].form.errors if r.context else "")
        self.r.refresh_from_db()
        self.assertTrue(self.r.arabic_enabled)

    def test_import_ignores_arabic_columns_when_off(self):
        from . import menu_import
        menu_import.apply_rows(self.r, [{"category": "Mains", "name": "Tea", "description": "", "price": "2",
                                         "available": True, "category_ar": "x", "name_ar": "شاي", "description_ar": ""}])
        self.assertEqual(MenuItem.objects.get(name="Tea").name_ar, "")
        self.client.force_login(self.owner)
        r = self.client.get(reverse("import_template", kwargs={"subdomain": "green"}))
        self.assertNotIn("arabic", r.content.decode("utf-8-sig"))


# ---- Owner menu page: categories ----

class OwnerCategoryTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = Restaurant.objects.create(arabic_enabled=True, name="A", subdomain="a")
        self.b = Restaurant.objects.create(arabic_enabled=True, name="B", subdomain="b")
        # Old categories often all have sort order 0.
        self.mains = MenuCategory.objects.create(restaurant=self.a, name="Mains")
        self.drinks = MenuCategory.objects.create(restaurant=self.a, name="Drinks")
        self.sweets = MenuCategory.objects.create(restaurant=self.a, name="Sweets")
        self.other = MenuCategory.objects.create(restaurant=self.b, name="B mains")
        MenuItem.objects.create(category=self.mains, name="Soup", price="4.00")
        self.owner = User.objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)

    def url(self, name, pk=None, sub="a"):
        kwargs = {"subdomain": sub}
        if pk:
            kwargs["pk"] = pk
        return reverse(name, kwargs=kwargs)

    def order(self):
        return list(self.a.categories.order_by("sort_order", "pk").values_list("name", flat=True))

    # Who can do what

    def test_kitchen_staff_cannot_use_category_pages(self):
        self.client.force_login(self.kitchen)
        self.assertEqual(self.client.get(self.url("category_add")).status_code, 403)
        self.assertEqual(self.client.post(self.url("category_add"), {"name": "X"}).status_code, 403)
        self.assertEqual(self.client.post(self.url("category_edit", self.mains.pk), {"name": "X"}).status_code, 403)
        self.assertEqual(self.client.post(self.url("category_move", self.drinks.pk), {"direction": "up"}).status_code, 403)
        self.assertEqual(self.client.post(self.url("category_delete", self.drinks.pk)).status_code, 403)
        self.assertTrue(MenuCategory.objects.filter(pk=self.drinks.pk).exists())
        self.assertFalse(MenuCategory.objects.filter(name="X").exists())

    def test_kitchen_staff_page_hides_empty_categories_and_tools(self):
        self.client.force_login(self.kitchen)
        r = self.client.get(self.url("menu_availability"))
        self.assertContains(r, "Mains")
        self.assertNotContains(r, "Drinks")
        self.assertNotContains(r, "+ Add category")

    def test_owner_sees_empty_categories_and_tools(self):
        self.client.force_login(self.owner)
        r = self.client.get(self.url("menu_availability"))
        self.assertContains(r, "Drinks")
        self.assertContains(r, "+ Add category")
        self.assertContains(r, self.url("category_edit", self.mains.pk))
        # Delete only shows for empty categories
        self.assertContains(r, self.url("category_delete", self.drinks.pk))
        self.assertNotContains(r, self.url("category_delete", self.mains.pk))

    def test_owner_cannot_touch_another_restaurants_category(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(self.url("category_edit", self.other.pk), {"name": "X"}).status_code, 404)
        self.assertEqual(self.client.post(self.url("category_delete", self.other.pk)).status_code, 404)
        self.assertEqual(self.client.post(self.url("category_move", self.other.pk), {"direction": "up"}).status_code, 404)
        self.assertEqual(self.client.get(self.url("category_add", sub="b")).status_code, 403)
        self.other.refresh_from_db()
        self.assertEqual(self.other.name, "B mains")

    # Add and rename

    def test_add_category_goes_last_in_this_restaurant(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.url("category_add"), {"name": "  Salads ", "name_ar": "سلطات"})
        salads = MenuCategory.objects.get(name="Salads")
        self.assertRedirects(r, self.url("menu_availability") + f"#cat-{salads.pk}", fetch_redirect_response=False)
        self.assertEqual(salads.restaurant, self.a)
        self.assertEqual(salads.name_ar, "سلطات")
        self.assertEqual(self.order()[-1], "Salads")

    def test_restaurant_field_in_post_is_ignored(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("category_add"), {"name": "Salads", "restaurant": self.b.pk})
        self.assertEqual(MenuCategory.objects.get(name="Salads").restaurant, self.a)

    def test_rename_category(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("category_edit", self.mains.pk), {"name": "Main dishes", "name_ar": "أطباق رئيسية"})
        self.mains.refresh_from_db()
        self.assertEqual(self.mains.name, "Main dishes")
        self.assertEqual(self.mains.name_ar, "أطباق رئيسية")

    def test_duplicate_or_blank_name_is_refused(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.url("category_add"), {"name": "drinks"})
        self.assertContains(r, "already have a category with this name")
        r = self.client.post(self.url("category_edit", self.mains.pk), {"name": ""})
        self.assertContains(r, "Please fix the items marked in red")
        self.assertEqual(self.a.categories.count(), 3)
        # Another restaurant may use the same name
        r = self.client.post(self.url("category_add"), {"name": "B mains"})
        self.assertEqual(r.status_code, 302)

    def test_keeping_the_same_name_is_fine(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.url("category_edit", self.mains.pk), {"name": "Mains", "name_ar": "رئيسية"})
        self.assertEqual(r.status_code, 302)

    # Order

    def test_move_up_and_down(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.order(), ["Mains", "Drinks", "Sweets"])
        self.client.post(self.url("category_move", self.sweets.pk), {"direction": "up"})
        self.assertEqual(self.order(), ["Mains", "Sweets", "Drinks"])
        self.client.post(self.url("category_move", self.mains.pk), {"direction": "down"})
        self.assertEqual(self.order(), ["Sweets", "Mains", "Drinks"])

    def test_moving_first_up_changes_nothing(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("category_move", self.mains.pk), {"direction": "up"})
        self.assertEqual(self.order(), ["Mains", "Drinks", "Sweets"])

    def test_customer_menu_follows_new_order(self):
        MenuItem.objects.create(category=self.sweets, name="Baklava", price="3.00")
        self.client.force_login(self.owner)
        self.client.post(self.url("category_move", self.sweets.pk), {"direction": "up"})
        self.client.post(self.url("category_move", self.sweets.pk), {"direction": "up"})
        self.client.logout()
        html = self.client.get("/menu/a/").content.decode()
        self.assertLess(html.index("Baklava"), html.index("Soup"))

    # Delete

    def test_delete_empty_category(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("category_delete", self.drinks.pk))
        self.assertFalse(MenuCategory.objects.filter(pk=self.drinks.pk).exists())

    def test_category_with_dishes_is_not_deleted(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.url("category_delete", self.mains.pk), follow=True)
        self.assertContains(r, "still has dishes")
        self.assertTrue(MenuCategory.objects.filter(pk=self.mains.pk).exists())
        self.assertTrue(MenuItem.objects.filter(name="Soup").exists())

    def test_delete_needs_post(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url("category_delete", self.drinks.pk)).status_code, 405)
        self.assertTrue(MenuCategory.objects.filter(pk=self.drinks.pk).exists())


# ---- Owner menu page: opening hours, tagline, language ----

class OwnerSettingsTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = Restaurant.objects.create(arabic_enabled=True, name="A", subdomain="a", tagline="Old line")
        self.b = Restaurant.objects.create(arabic_enabled=True, name="B", subdomain="b")
        self.owner = User.objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)

    def url(self, sub="a"):
        return reverse("restaurant_settings", kwargs={"subdomain": sub})

    def data(self, **changes):
        d = {"name": "A", "phone": "", "theme_color": "#0e6b57",
             **week_data("10:00", "22:30"), "tagline": "Fresh food",
             "tagline_ar": "أكل طازج", "default_language": "ar"}
        d.update(changes)
        return d

    def test_owner_saves_settings(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.url(), self.data())
        self.assertRedirects(r, reverse("menu_availability", kwargs={"subdomain": "a"}), fetch_redirect_response=False)
        self.a.refresh_from_db()
        hours = pickup_slots.Hours(self.a, None, None)
        self.assertEqual(hours.for_weekday(0), (time(10, 0), time(22, 30)))
        self.assertEqual(hours.for_weekday(6), (time(10, 0), time(22, 30)))
        self.assertEqual(self.a.tagline, "Fresh food")
        self.assertEqual(self.a.tagline_ar, "أكل طازج")
        self.assertEqual(self.a.default_language, "ar")

    def test_after_midnight_hours_are_allowed(self):
        self.client.force_login(self.owner)
        self.client.post(self.url(), self.data(**week_data("17:00", "02:00")))
        self.assertEqual(pickup_slots.Hours(self.a, None, None).for_weekday(3), (time(17, 0), time(2, 0)))

    def test_bad_values_are_refused(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.url(), self.data(**{"day0-opens_at": "", "day1-closes_at": "25:00"},
                                                   default_language="fr"))
        self.assertContains(r, "Please fix the items marked in red")
        self.assertContains(r, "Enter the opening and closing time, or tick Closed")
        self.a.refresh_from_db()
        self.assertFalse(self.a.day_hours.exists())
        self.assertEqual(self.a.default_language, "en")

    def test_other_fields_cannot_be_changed_here(self):
        self.client.force_login(self.owner)
        self.client.post(self.url(), self.data(subdomain="x", tax_rate="50", arabic_enabled=""))
        self.a.refresh_from_db()
        self.assertEqual(self.a.subdomain, "a")
        self.assertTrue(self.a.arabic_enabled)
        self.assertEqual(self.a.tax_rate, 0)

    def test_kitchen_staff_cannot_change_settings(self):
        self.client.force_login(self.kitchen)
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.assertEqual(self.client.post(self.url(), self.data()).status_code, 403)
        self.a.refresh_from_db()
        self.assertEqual(self.a.tagline, "Old line")

    def test_kitchen_staff_menu_page_has_no_settings_link(self):
        self.client.force_login(self.kitchen)
        r = self.client.get(reverse("menu_availability", kwargs={"subdomain": "a"}))
        self.assertNotContains(r, self.url())

    def test_owner_menu_page_shows_current_settings(self):
        self.client.force_login(self.owner)
        r = self.client.get(reverse("menu_availability", kwargs={"subdomain": "a"}))
        self.assertContains(r, self.url())
        self.assertContains(r, "11:00 AM to 9:00 PM")
        self.assertContains(r, "English first")

    def test_owner_cannot_change_another_restaurant(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(self.url("b"), self.data()).status_code, 403)
        self.b.refresh_from_db()
        self.assertEqual(self.b.tagline, "")

    def test_new_tagline_shows_on_customer_menu(self):
        self.client.force_login(self.owner)
        self.client.post(self.url(), self.data(default_language="en"))
        self.client.logout()
        self.assertContains(self.client.get("/menu/a/"), "Fresh food")


# ---- Settings page: name, phone, colour, logo, cover photo (replaces the admin link) ----

class OwnerSettingsPicturesTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(MEDIA_ROOT=tmp.name)
        override.enable()
        self.addCleanup(override.disable)
        User = get_user_model()
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        self.owner = User.objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
        self.client.force_login(self.owner)
        self.url = reverse("restaurant_settings", kwargs={"subdomain": "a"})

    def data(self, **changes):
        d = {"name": "A", "phone": "", "theme_color": "#0e6b57", **week_data(),
             "tagline": ""}
        d.update(changes)
        return d

    def test_name_phone_and_colour_are_saved(self):
        self.client.post(self.url, self.data(name="Green Bowl", phone="(313) 555-0123", theme_color="#AA3300"))
        self.a.refresh_from_db()
        self.assertEqual(self.a.name, "Green Bowl")
        self.assertEqual(self.a.phone, "(313) 555-0123")
        self.assertEqual(self.a.theme_color, "#aa3300")

    def test_colour_must_be_a_real_colour(self):
        # It goes into the page's CSS, so anything else is refused.
        r = self.client.post(self.url, self.data(theme_color="red;}"))
        self.assertContains(r, "Please pick a colour")
        self.a.refresh_from_db()
        self.assertEqual(self.a.theme_color, "#0e6b57")

    def test_blank_name_is_refused(self):
        self.client.post(self.url, self.data(name=""))
        self.a.refresh_from_db()
        self.assertEqual(self.a.name, "A")

    def test_logo_and_cover_upload_replace_remove(self):
        self.client.post(self.url, self.data(logo=png_upload("l1.png"), cover_image=png_upload("c1.png")))
        self.a.refresh_from_db()
        first_logo = self.a.logo.name
        self.assertTrue(first_logo)
        self.assertTrue(self.a.cover_image)
        storage = self.a.logo.storage

        self.client.post(self.url, self.data(logo=png_upload("l2.png")))
        self.a.refresh_from_db()
        self.assertNotEqual(self.a.logo.name, first_logo)
        self.assertFalse(storage.exists(first_logo))
        self.assertTrue(self.a.cover_image)  # untouched

        cover = self.a.cover_image.name
        self.client.post(self.url, self.data(remove_cover_image="on"))
        self.a.refresh_from_db()
        self.assertFalse(self.a.cover_image)
        self.assertFalse(storage.exists(cover))
        self.assertTrue(self.a.logo)

    def test_non_image_is_refused(self):
        bad = SimpleUploadedFile("logo.png", b"not an image", content_type="image/png")
        r = self.client.post(self.url, self.data(logo=bad, name="Changed"))
        self.assertContains(r, "Upload a valid image")
        self.assertContains(r, "<title>Settings - A</title>")
        self.a.refresh_from_db()
        self.assertFalse(self.a.logo)
        self.assertEqual(self.a.name, "A")

    def test_orders_page_has_no_admin_link_for_owners(self):
        r = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))
        self.assertNotContains(r, f'href="{reverse("admin:index")}"')
        self.assertNotContains(r, "Menu and settings")

    def test_superuser_still_has_admin_link(self):
        boss = get_user_model().objects.create_superuser("boss", password="pw12345!")
        self.client.force_login(boss)
        r = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))
        self.assertContains(r, f'href="{reverse("admin:index")}"')


# ---- Hide a dish instead of deleting it ----

class HideDishTests(TestCase):
    def setUp(self):
        User = get_user_model()
        # Open 24 hours so the cart and checkout work at any time of day.
        self.a = Restaurant.objects.create(name="A", subdomain="a", opens_at=time(0, 0), closes_at=time(0, 0))
        self.b = Restaurant.objects.create(name="B", subdomain="b")
        cat = MenuCategory.objects.create(restaurant=self.a, name="Mains")
        self.soup = MenuItem.objects.create(category=cat, name="Lentil Soup", price="4.00")
        self.stew = MenuItem.objects.create(category=cat, name="Lamb Stew", price="9.00")
        self.other = MenuItem.objects.create(
            category=MenuCategory.objects.create(restaurant=self.b, name="Mains"), name="Other", price="1.00")
        self.owner = User.objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)

    def hide_url(self, item, sub="a"):
        return reverse("dish_set_hidden", kwargs={"subdomain": sub, "pk": item.pk})

    def menu_page(self):
        return reverse("menu_availability", kwargs={"subdomain": "a"})

    def test_owner_hides_and_shows_again(self):
        self.client.force_login(self.owner)
        self.client.post(self.hide_url(self.soup), {"hidden": "1"})
        self.soup.refresh_from_db()
        self.assertTrue(self.soup.hidden)
        r = self.client.get(self.menu_page())
        self.assertContains(r, "Show again")
        self.client.post(self.hide_url(self.soup), {"hidden": "0"})
        self.soup.refresh_from_db()
        self.assertFalse(self.soup.hidden)

    def test_hide_from_edit_form(self):
        self.client.force_login(self.owner)
        self.client.post(reverse("dish_edit", kwargs={"subdomain": "a", "pk": self.soup.pk}), {
            "name": "Lentil Soup", "category": self.soup.category_id, "price": "4.00",
            "available": "on", "hidden": "on"})
        self.soup.refresh_from_db()
        self.assertTrue(self.soup.hidden)

    def test_customer_menu_leaves_out_hidden_dish(self):
        self.soup.hidden = True
        self.soup.save()
        r = self.client.get("/menu/a/")
        self.assertNotContains(r, "Lentil Soup")
        self.assertContains(r, "Lamb Stew")

    def test_hidden_dish_cannot_be_added_to_cart(self):
        self.soup.hidden = True
        self.soup.save()
        self.client.post("/menu/a/add/", {"item_id": self.soup.pk, "quantity": 1})
        self.client.post("/menu/a/cart/set/", {"item_id": self.soup.pk, "quantity": 1})
        self.assertEqual(self.client.session.get("cart", {}).get("a", {}), {})

    def test_dish_already_in_cart_drops_out_when_hidden(self):
        self.client.post("/menu/a/add/", {"item_id": self.soup.pk, "quantity": 1})
        self.soup.hidden = True
        self.soup.save()
        r = self.client.get("/menu/a/cart/")
        self.assertNotContains(r, "Lentil Soup")

    def test_hidden_dish_keeps_its_old_orders(self):
        order = Order.objects.create(restaurant=self.a, customer_name="Ada", phone_number="5550100")
        OrderItem.objects.create(order=order, menu_item=self.soup, quantity=1, unit_price="4.00")
        self.client.force_login(self.owner)
        self.client.post(self.hide_url(self.soup), {"hidden": "1"})
        self.assertEqual(order.items.get().menu_item, self.soup)

    def test_kitchen_staff_do_not_see_hidden_dishes_and_cannot_hide(self):
        self.soup.hidden = True
        self.soup.save()
        self.client.force_login(self.kitchen)
        r = self.client.get(self.menu_page())
        self.assertNotContains(r, "Lentil Soup")
        self.assertContains(r, "Lamb Stew")
        self.assertEqual(self.client.post(self.hide_url(self.stew), {"hidden": "1"}).status_code, 403)
        self.stew.refresh_from_db()
        self.assertFalse(self.stew.hidden)

    def test_owner_cannot_hide_another_restaurants_dish(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(self.hide_url(self.other), {"hidden": "1"}).status_code, 404)
        self.other.refresh_from_db()
        self.assertFalse(self.other.hidden)

    def test_hide_needs_post(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.hide_url(self.soup)).status_code, 405)

    def test_import_listing_a_hidden_dish_shows_it_again(self):
        self.soup.hidden = True
        self.soup.save()
        menu_import.apply_rows(self.a, [{"category": "Mains", "name": "Lentil Soup", "description": "",
                                         "price": "4.50", "available": True}], False)
        self.soup.refresh_from_db()
        self.assertFalse(self.soup.hidden)


# ---- Owners use the Owner role, not "Staff status", so they can't open the Django admin ----

class OwnerRoleTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        MenuItem.objects.create(category=MenuCategory.objects.create(restaurant=self.a, name="Mains"),
                                name="Soup", price="4.00")
        self.owner = User.objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)
        self.boss = User.objects.create_superuser("boss", password="pw12345!")

    def test_new_profiles_are_kitchen_staff(self):
        self.assertEqual(self.kitchen.staff_profile.role, "kitchen")

    def test_owner_cannot_open_django_admin(self):
        self.client.force_login(self.owner)
        r = self.client.get(reverse("admin:index"))
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("admin:login"), r["Location"])
        r = self.client.get(reverse("admin:ordering_menuitem_changelist"))
        self.assertEqual(r.status_code, 302)

    def test_owner_still_uses_owner_pages(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse("restaurant_settings", kwargs={"subdomain": "a"})).status_code, 200)
        self.assertEqual(self.client.get(reverse("dish_add", kwargs={"subdomain": "a"})).status_code, 200)
        self.assertEqual(self.client.get(reverse("import_upload", kwargs={"subdomain": "a"})).status_code, 200)
        r = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))
        self.assertContains(r, "Manage")
        self.assertContains(r, reverse("import_upload", kwargs={"subdomain": "a"}))

    def test_kitchen_staff_get_no_owner_pages(self):
        self.client.force_login(self.kitchen)
        self.assertEqual(self.client.get(reverse("restaurant_settings", kwargs={"subdomain": "a"})).status_code, 403)
        r = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))
        self.assertNotContains(r, reverse("import_upload", kwargs={"subdomain": "a"}))

    def test_staff_status_alone_does_not_make_an_owner(self):
        self.kitchen.is_staff = True
        self.kitchen.save()
        self.client.force_login(self.kitchen)
        self.assertEqual(self.client.get(reverse("restaurant_settings", kwargs={"subdomain": "a"})).status_code, 403)

    def test_superuser_keeps_admin_and_owner_pages(self):
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
        self.assertEqual(self.client.get(reverse("restaurant_settings", kwargs={"subdomain": "a"})).status_code, 200)

    def test_migration_turns_staff_status_owners_into_owner_role(self):
        import importlib
        from django.apps import apps
        migration = importlib.import_module("ordering.migrations.0018_staffprofile_role")
        User = get_user_model()
        old_owner = User.objects.create_user("old_owner", password="pw12345!", is_staff=True)
        StaffProfile.objects.create(user=old_owner, restaurant=self.a)
        self.boss.is_staff = True
        self.boss.save()
        StaffProfile.objects.create(user=self.boss, restaurant=self.a)

        migration.owners_from_staff_status(apps, None)

        old_owner.refresh_from_db()
        self.assertFalse(old_owner.is_staff)
        self.assertEqual(old_owner.staff_profile.role, "owner")
        self.kitchen.refresh_from_db()
        self.assertEqual(self.kitchen.staff_profile.role, "kitchen")
        self.boss.refresh_from_db()
        self.assertTrue(self.boss.is_staff)  # superusers untouched
        self.assertEqual(self.boss.staff_profile.role, "kitchen")


# ---- Per-day opening hours and closed days (holidays) ----

from .models import ClosedDate, DayHours


class PerDayHoursRulesTests(TestCase):
    """The slot and open/closed rules with different hours per day. Fixed clock: Mon Dec 7 2026."""

    def setUp(self):
        self.r = Restaurant.objects.create(
            name="Week", subdomain="week", opens_at=clock_time(11, 0), closes_at=clock_time(21, 0)
        )
        self.now = local(2026, 12, 7, 10, 0)  # Monday, before opening

    def set_day(self, weekday, opens=None, closes=None, closed=False):
        DayHours.objects.update_or_create(restaurant=self.r, weekday=weekday, defaults={
            "closed": closed, "opens_at": opens, "closes_at": closes})

    def days(self):
        return {day: slots for day, slots in pickup_slots.available_slots(self.r, self.now)}

    def test_closed_weekday_has_no_slots(self):
        self.set_day(1, closed=True)  # Tuesday
        days = self.days()
        self.assertNotIn(local(2026, 12, 8, 0).date(), days)
        self.assertIn(local(2026, 12, 9, 0).date(), days)

    def test_one_day_with_its_own_hours(self):
        self.set_day(4, clock_time(12, 0), clock_time(23, 0))  # Friday
        friday = self.days()[local(2026, 12, 11, 0).date()]
        self.assertEqual(friday[0], local(2026, 12, 11, 12, 30))
        self.assertEqual(friday[-1], local(2026, 12, 11, 22, 30))
        monday = self.days()[local(2026, 12, 7, 0).date()]
        self.assertEqual(monday[0], local(2026, 12, 7, 11, 30))  # other days keep the usual hours

    def test_closed_date_has_no_slots_and_is_refused(self):
        ClosedDate.objects.create(restaurant=self.r, date=local(2026, 12, 9, 0).date(), note="Holiday")
        self.assertNotIn(local(2026, 12, 9, 0).date(), self.days())
        with self.assertRaises(django_forms.ValidationError):
            pickup_slots.parse_pickup_choice(self.r, "2026-12-09T12:00", self.now)

    def test_closed_today_means_after_hours(self):
        ClosedDate.objects.create(restaurant=self.r, date=local(2026, 12, 7, 0).date())
        self.assertEqual(pickup_slots.ordering_mode(self.r, local(2026, 12, 7, 13, 0)), pickup_slots.AFTER_HOURS)
        self.assertEqual(pickup_slots.hours_label(self.r, local(2026, 12, 7, 13, 0)), "closed today")

    def test_late_night_from_yesterday_still_open_today(self):
        self.set_day(4, clock_time(17, 0), clock_time(2, 0))  # Friday night to Saturday 2 AM
        self.set_day(5, closed=True)  # Saturday closed
        self.assertEqual(pickup_slots.ordering_mode(self.r, local(2026, 12, 12, 1, 0)), pickup_slots.OPEN)
        self.assertEqual(pickup_slots.ordering_mode(self.r, local(2026, 12, 12, 12, 0)), pickup_slots.AFTER_HOURS)

    def test_24_hours_every_day_has_no_last_orders(self):
        self.r.opens_at = self.r.closes_at = clock_time(0, 0)
        self.r.save()
        self.assertEqual(pickup_slots.ordering_mode(self.r, local(2026, 12, 7, 23, 55)), pickup_slots.OPEN)

    def test_24_hour_day_before_a_closed_day_has_last_orders(self):
        self.r.opens_at = self.r.closes_at = clock_time(0, 0)
        self.r.save()
        self.set_day(1, closed=True)  # Tuesday
        self.assertEqual(pickup_slots.ordering_mode(self.r, local(2026, 12, 7, 23, 50)), pickup_slots.LAST_ORDERS)

    def test_overlapping_days_give_no_duplicate_slots(self):
        self.set_day(0, clock_time(11, 0), clock_time(3, 0))  # Monday until 3 AM Tuesday
        self.set_day(1, clock_time(1, 0), clock_time(9, 0))   # Tuesday from 1 AM
        all_slots = [s for _, slots in pickup_slots.available_slots(self.r, self.now) for s in slots]
        self.assertEqual(len(all_slots), len(set(all_slots)))

    def test_label_shows_today_when_days_differ(self):
        self.set_day(4, clock_time(12, 0), clock_time(23, 0))
        self.assertEqual(pickup_slots.hours_label(self.r, self.now), "today 11:00 AM to 9:00 PM")
        self.assertEqual(pickup_slots.hours_label(self.r, local(2026, 12, 11, 9, 0)), "today 12:00 PM to 11:00 PM")

    def test_label_unchanged_when_every_day_is_the_same(self):
        for d in range(7):
            self.set_day(d, clock_time(11, 0), clock_time(21, 0))
        self.assertEqual(pickup_slots.hours_label(self.r, self.now), "11:00 AM to 9:00 PM")

    def test_week_summary_joins_same_days(self):
        self.set_day(5, closed=True)
        self.set_day(6, clock_time(12, 0), clock_time(20, 0))
        self.assertEqual(pickup_slots.week_summary(self.r), [
            ("Mon to Fri", "11:00 AM to 9:00 PM"), ("Sat", "Closed"), ("Sun", "12:00 PM to 8:00 PM")])


class OwnerHoursPageTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        self.b = Restaurant.objects.create(name="B", subdomain="b")
        self.owner = User.objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)
        self.url = reverse("restaurant_settings", kwargs={"subdomain": "a"})
        self.today = timezone.localdate()

    def data(self, **changes):
        d = {"name": "A", "phone": "", "theme_color": "#0e6b57", "tagline": "", **week_data()}
        d.update(changes)
        return d

    def test_page_shows_seven_days_with_current_hours(self):
        self.client.force_login(self.owner)
        r = self.client.get(self.url)
        for name in ("Monday", "Wednesday", "Sunday"):
            self.assertContains(r, name)
        self.assertContains(r, 'name="day6-opens_at" value="11:00"')

    def test_save_closed_day_and_own_hours(self):
        self.client.force_login(self.owner)
        data = self.data(**{"day6-closed": "on", "day6-opens_at": "", "day6-closes_at": "",
                            "day4-opens_at": "12:00", "day4-closes_at": "23:30"})
        r = self.client.post(self.url, data)
        self.assertEqual(r.status_code, 302)
        hours = pickup_slots.Hours(self.a, None, None)
        self.assertIsNone(hours.for_weekday(6))
        self.assertEqual(hours.for_weekday(4), (clock_time(12, 0), clock_time(23, 30)))
        self.assertEqual(hours.for_weekday(0), (clock_time(11, 0), clock_time(21, 0)))
        # Saving again updates the same seven rows instead of adding more.
        self.client.post(self.url, self.data())
        self.assertEqual(self.a.day_hours.count(), 7)
        self.assertIsNotNone(pickup_slots.Hours(self.a, None, None).for_weekday(6))

    def test_menu_page_shows_week_and_closed_days(self):
        self.client.force_login(self.owner)
        self.client.post(self.url, self.data(**{"day6-closed": "on"}))
        ClosedDate.objects.create(restaurant=self.a, date=self.today + timedelta(days=3))
        r = self.client.get(reverse("menu_availability", kwargs={"subdomain": "a"}))
        self.assertContains(r, "Mon to Sat: 11:00 AM to 9:00 PM")
        self.assertContains(r, "Sun: Closed")
        self.assertContains(r, "Closed on:")

    def test_add_and_remove_closed_day(self):
        self.client.force_login(self.owner)
        day = self.today + timedelta(days=5)
        add = reverse("closed_date_add", kwargs={"subdomain": "a"})
        self.client.post(add, {"date": day.isoformat(), "note": "Eid"})
        closed = ClosedDate.objects.get(restaurant=self.a)
        self.assertEqual((closed.date, closed.note), (day, "Eid"))
        self.assertContains(self.client.get(self.url), "Eid")
        r = self.client.post(add, {"date": day.isoformat()})
        self.assertContains(r, "already in the list")
        self.client.post(reverse("closed_date_remove", kwargs={"subdomain": "a", "pk": closed.pk}))
        self.assertFalse(ClosedDate.objects.exists())

    def test_past_date_is_refused(self):
        self.client.force_login(self.owner)
        r = self.client.post(reverse("closed_date_add", kwargs={"subdomain": "a"}),
                             {"date": (self.today - timedelta(days=1)).isoformat()})
        self.assertContains(r, "already passed")
        self.assertFalse(ClosedDate.objects.exists())

    def test_kitchen_staff_and_other_restaurants_cannot_change_closed_days(self):
        other = ClosedDate.objects.create(restaurant=self.b, date=self.today + timedelta(days=2))
        self.client.force_login(self.kitchen)
        r = self.client.post(reverse("closed_date_add", kwargs={"subdomain": "a"}), {"date": self.today.isoformat()})
        self.assertEqual(r.status_code, 403)
        self.client.force_login(self.owner)
        r = self.client.post(reverse("closed_date_remove", kwargs={"subdomain": "a", "pk": other.pk}))
        self.assertEqual(r.status_code, 404)
        self.assertTrue(ClosedDate.objects.filter(pk=other.pk).exists())

    def test_checkout_offers_no_times_on_a_closed_day(self):
        day = self.today + timedelta(days=2)
        ClosedDate.objects.create(restaurant=self.a, date=day)
        keys = [d["key"] for d in pickup_slots.schedule_days(self.a)]
        self.assertNotIn(day.isoformat(), keys)
        self.assertIn((self.today + timedelta(days=3)).isoformat(), keys)


# ---- Creating an owner in the admin, then logging in on the staff login page ----

class CreateOwnerInAdminTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        self.boss = User.objects.create_superuser("boss", password="pw12345!")
        self.client.force_login(self.boss)

    def add_user(self, profile=None):
        data = {
            "username": "newowner", "password1": "Sup3r-secret-pw", "password2": "Sup3r-secret-pw",
            "usable_password": "true",
            "staff_profile-TOTAL_FORMS": "1", "staff_profile-INITIAL_FORMS": "0",
            "staff_profile-MIN_NUM_FORMS": "1", "staff_profile-MAX_NUM_FORMS": "1",
            "staff_profile-0-restaurant": "", "staff_profile-0-role": "kitchen",
            "_save": "Save",
        }
        if profile:
            data.update({"staff_profile-0-restaurant": str(profile[0].pk), "staff_profile-0-role": profile[1]})
        return self.client.post(reverse("admin:auth_user_add"), data)

    def test_new_user_needs_a_restaurant(self):
        r = self.add_user()
        self.assertEqual(r.status_code, 200)  # form shown again with an error
        self.assertFalse(get_user_model().objects.filter(username="newowner").exists())

    def test_new_owner_logs_in_and_reaches_orders_and_settings(self):
        r = self.add_user((self.a, "owner"))
        self.assertEqual(r.status_code, 302)
        user = get_user_model().objects.get(username="newowner")
        self.assertEqual(user.staff_profile.role, "owner")
        self.assertFalse(user.is_staff)
        self.client.logout()
        r = self.client.post(reverse("login"), {"username": "newowner", "password": "Sup3r-secret-pw"}, follow=True)
        self.assertEqual(r.redirect_chain[-1][0], reverse("restaurant_orders", kwargs={"subdomain": "a"}))
        self.assertEqual(self.client.get(reverse("restaurant_settings", kwargs={"subdomain": "a"})).status_code, 200)

    def test_account_without_restaurant_gets_a_clear_page(self):
        get_user_model().objects.create_user("lonely", password="pw12345!")
        self.client.logout()
        r = self.client.post(reverse("login"), {"username": "lonely", "password": "pw12345!"}, follow=True)
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "isn't linked to a restaurant", status_code=403)


class OpeningPrepTests(TestCase):
    """The first pickup time is 30 minutes after opening, unless the day before runs straight into it."""

    def setUp(self):
        self.r = Restaurant.objects.create(name="Prep", subdomain="prep", opens_at=clock_time(7, 0), closes_at=clock_time(15, 0))
        self.now = local(2026, 12, 7, 5, 0)  # Monday, before opening

    def first_slot(self, day):
        return dict(pickup_slots.available_slots(self.r, self.now))[day][0]

    def test_first_slot_is_half_an_hour_after_opening(self):
        self.assertEqual(self.first_slot(local(2026, 12, 7, 0).date()), local(2026, 12, 7, 7, 30))

    def test_applies_to_a_day_with_its_own_hours(self):
        DayHours.objects.create(restaurant=self.r, weekday=2, opens_at=clock_time(10, 0), closes_at=clock_time(18, 0))
        self.assertEqual(self.first_slot(local(2026, 12, 9, 0).date()), local(2026, 12, 9, 10, 30))

    def test_open_24_hours_has_no_gap_at_midnight(self):
        self.r.opens_at = self.r.closes_at = clock_time(0, 0)
        self.r.save()
        slots = [s for _, ss in pickup_slots.available_slots(self.r, self.now) for s in ss]
        self.assertIn(local(2026, 12, 8, 0, 0), slots)

    def test_24_hour_day_after_a_closed_day_does_get_the_gap(self):
        self.r.opens_at = self.r.closes_at = clock_time(0, 0)
        self.r.save()
        DayHours.objects.create(restaurant=self.r, weekday=0, closed=True)  # Monday closed
        slots = [s for _, ss in pickup_slots.available_slots(self.r, self.now) for s in ss]
        self.assertNotIn(local(2026, 12, 8, 0, 0), slots)
        self.assertIn(local(2026, 12, 8, 0, 30), slots)


class KitchenCardTaxTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.r = Restaurant.objects.create(name="T", subdomain="t", tax_rate=Decimal("6"),
                                           opens_at=time(0, 0), closes_at=time(0, 0))
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains")
        self.item = MenuItem.objects.create(category=cat, name="Dish", price=Decimal("10.99"))
        self.owner = User.objects.create_user("owner_t", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.r, role="owner")

    def place_order(self):
        self.client.post(reverse("cart_set", kwargs={"subdomain": "t"}), {"item_id": self.item.pk, "quantity": 1})
        self.client.post(reverse("checkout", kwargs={"subdomain": "t"}), {
            "customer_name": "Ada", "phone_number": "313-555-0100", "pickup_mode": "asap"})
        return Order.objects.get(restaurant=self.r)

    def test_kitchen_card_shows_subtotal_tax_and_total_with_tax(self):
        order = self.place_order()
        self.assertEqual(order.total_price, Decimal("11.65"))
        self.client.force_login(self.owner)
        r = self.client.get(reverse("orders_partial", kwargs={"subdomain": "t"}))
        self.assertContains(r, 'Subtotal <bdi dir="ltr">$10.99</bdi> + tax <bdi dir="ltr">$0.66</bdi>')
        self.assertContains(r, 'Total to pay: <bdi dir="ltr">$11.65</bdi>')

    def test_menu_page_shows_tax_rate(self):
        self.client.force_login(self.owner)
        r = self.client.get(reverse("menu_availability", kwargs={"subdomain": "t"}))
        self.assertContains(r, "Sales tax:</strong> 6%")
        self.r.tax_rate = 0
        self.r.save()
        r = self.client.get(reverse("menu_availability", kwargs={"subdomain": "t"}))
        self.assertContains(r, "none (0%)")


# ---- Dishes without sales tax ----

class TaxableDishTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.r = Restaurant.objects.create(name="T", subdomain="t", tax_rate=Decimal("6"),
                                           opens_at=time(0, 0), closes_at=time(0, 0))
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains")
        self.meal = MenuItem.objects.create(category=cat, name="Meal", price=Decimal("10.00"))
        self.water = MenuItem.objects.create(category=cat, name="Water", price=Decimal("2.00"), taxable=False)
        self.owner = User.objects.create_user("owner_t", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.r, role="owner")
        self.kitchen = User.objects.create_user("kitchen_t", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.r)

    def add(self, item, qty=1):
        self.client.post(reverse("cart_set", kwargs={"subdomain": "t"}), {"item_id": item.pk, "quantity": qty})

    def test_new_dishes_are_taxable(self):
        self.assertTrue(self.meal.taxable)

    def test_tax_only_on_taxable_dishes(self):
        self.add(self.meal)
        self.add(self.water, 2)
        self.client.post(reverse("checkout", kwargs={"subdomain": "t"}), {
            "customer_name": "Ada", "phone_number": "313-555-0100", "pickup_mode": "asap"})
        order = Order.objects.get(restaurant=self.r)
        self.assertEqual(order.subtotal, Decimal("14.00"))
        self.assertEqual(order.tax_amount, Decimal("0.60"))  # 6% of the $10 meal only
        self.assertEqual(order.total_price, Decimal("14.60"))

    def test_cart_page_shows_the_same_tax(self):
        self.add(self.meal)
        self.add(self.water)
        r = self.client.get(reverse("cart", kwargs={"subdomain": "t"}))
        self.assertEqual(r.context["tax"], Decimal("0.60"))
        self.assertEqual(r.context["total"], Decimal("12.60"))

    def test_only_untaxed_dishes_means_no_tax(self):
        self.add(self.water)
        r = self.client.get(reverse("cart", kwargs={"subdomain": "t"}))
        self.assertEqual(r.context["tax"], Decimal("0.00"))

    def dish_data(self, **changes):
        d = {"name": "Meal", "category": self.meal.category_id, "price": "10.00", "available": "on"}
        d.update(changes)
        return d

    def test_owner_unticks_taxable(self):
        self.client.force_login(self.owner)
        self.client.post(reverse("dish_edit", kwargs={"subdomain": "t", "pk": self.meal.pk}), self.dish_data())
        self.meal.refresh_from_db()
        self.assertFalse(self.meal.taxable)
        self.client.post(reverse("dish_edit", kwargs={"subdomain": "t", "pk": self.meal.pk}),
                         self.dish_data(taxable="on"))
        self.meal.refresh_from_db()
        self.assertTrue(self.meal.taxable)
        r = self.client.get(reverse("menu_availability", kwargs={"subdomain": "t"}))
        self.assertContains(r, "No tax")  # the water

    def test_kitchen_staff_cannot_change_taxable(self):
        self.client.force_login(self.kitchen)
        r = self.client.post(reverse("dish_edit", kwargs={"subdomain": "t", "pk": self.meal.pk}), self.dish_data())
        self.assertEqual(r.status_code, 403)
        self.meal.refresh_from_db()
        self.assertTrue(self.meal.taxable)
        r = self.client.get(reverse("menu_availability", kwargs={"subdomain": "t"}))
        self.assertNotContains(r, "No tax")

    def test_superuser_changes_it_in_the_admin_list(self):
        boss = get_user_model().objects.create_superuser("boss", password="pw12345!")
        self.client.force_login(boss)
        r = self.client.get(reverse("admin:ordering_menuitem_change", args=[self.meal.pk]))
        self.assertContains(r, 'name="taxable"')


# ---- "Noted" on orders the customer cancelled ----

class NotedCancelTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.r = Restaurant.objects.create(name="R", subdomain="r", opens_at=time(0, 0), closes_at=time(0, 0))
        self.other = Restaurant.objects.create(name="O", subdomain="o")
        self.kitchen = User.objects.create_user("kitchen_r", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.r)
        self.order = Order.objects.create(restaurant=self.r, customer_name="Ada", phone_number="5550100",
                                          status="cancelled", rejection_reason=Order.CANCELLED_BY_CUSTOMER)
        self.client.force_login(self.kitchen)

    def noted_url(self, order, sub="r"):
        return reverse("note_cancelled_order", kwargs={"subdomain": sub, "order_id": order.pk})

    def page(self):
        return self.client.get(reverse("orders_partial", kwargs={"subdomain": "r"}))

    def test_fresh_cancel_shows_at_top_with_noted_button(self):
        r = self.page()
        self.assertEqual([o.pk for o in r.context["just_cancelled"]], [self.order.pk])
        self.assertContains(r, self.noted_url(self.order))

    def test_noted_moves_it_to_finished_today(self):
        self.client.post(self.noted_url(self.order))
        self.order.refresh_from_db()
        self.assertIsNotNone(self.order.cancel_noted_at)
        r = self.page()
        self.assertEqual(list(r.context["just_cancelled"]), [])
        self.assertIn(self.order.pk, [o.pk for o in r.context["done"]])
        self.assertNotContains(r, self.noted_url(self.order))

    def test_only_customer_cancels_can_be_noted(self):
        rejected = Order.objects.create(restaurant=self.r, customer_name="Bo", phone_number="5550101",
                                        status="cancelled", rejection_reason="Out of stock")
        pending = Order.objects.create(restaurant=self.r, customer_name="Cy", phone_number="5550102")
        self.client.post(self.noted_url(rejected))
        self.client.post(self.noted_url(pending))
        rejected.refresh_from_db()
        pending.refresh_from_db()
        self.assertIsNone(rejected.cancel_noted_at)
        self.assertIsNone(pending.cancel_noted_at)
        self.assertEqual(pending.status, "pending")

    def test_other_restaurants_order_is_not_reachable(self):
        theirs = Order.objects.create(restaurant=self.other, customer_name="Di", phone_number="5550103",
                                      status="cancelled", rejection_reason=Order.CANCELLED_BY_CUSTOMER)
        self.assertEqual(self.client.post(self.noted_url(theirs, "r")).status_code, 404)
        self.assertEqual(self.client.post(self.noted_url(theirs, "o")).status_code, 403)
        theirs.refresh_from_db()
        self.assertIsNone(theirs.cancel_noted_at)

    def test_needs_post_and_login(self):
        self.assertEqual(self.client.get(self.noted_url(self.order)).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.post(self.noted_url(self.order)).status_code, 302)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.cancel_noted_at)


class TextLengthLimitTests(TestCase):
    """Free-text boxes have a maximum length, so nobody can send megabytes of text."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from .models import StaffProfile

        # Open 24 hours, so "as soon as possible" works whatever time the tests run.
        self.restaurant = Restaurant.objects.create(
            name="Green Bowl", subdomain="green-bowl", opens_at=time(0, 0), closes_at=time(0, 0), arabic_enabled=True
        )
        self.category = MenuCategory.objects.create(restaurant=self.restaurant, name="Mains", sort_order=1)
        self.item = MenuItem.objects.create(category=self.category, name="Soup", price=Decimal("4.00"))
        self.owner = get_user_model().objects.create_user("owner", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.restaurant, role="owner")

    def checkout(self, notes):
        self.client.post("/menu/green-bowl/add/", {"item_id": self.item.pk, "quantity": 1})
        return self.client.post("/menu/green-bowl/checkout/", {
            "customer_name": "Ada", "phone_number": "313-555-0100", "customer_notes": notes,
        })

    def test_notes_up_to_500_characters_are_accepted(self):
        self.checkout("x" * 500)
        self.assertEqual(Order.objects.get().customer_notes, "x" * 500)

    def test_notes_longer_than_500_characters_are_refused(self):
        r = self.checkout("x" * 501)
        self.assertEqual(r.status_code, 200)  # the checkout page again, with an error
        self.assertFalse(Order.objects.exists())
        self.assertContains(r, "at most 500 characters")

    def test_checkout_notes_box_stops_typing_at_500(self):
        self.client.post("/menu/green-bowl/add/", {"item_id": self.item.pk, "quantity": 1})
        r = self.client.get("/menu/green-bowl/checkout/")
        self.assertContains(r, 'maxlength="500"')

    def dish_data(self, **changes):
        data = {"name": "Soup", "category": self.category.pk, "price": "4.00", "description": "",
                "name_ar": "", "description_ar": "", "available": "on"}
        data.update(changes)
        return data

    def test_dish_description_limit(self):
        from django.urls import reverse
        self.client.force_login(self.owner)
        url = reverse("dish_edit", kwargs={"subdomain": "green-bowl", "pk": self.item.pk})

        r = self.client.post(url, self.dish_data(description="d" * 1001))
        self.assertEqual(r.status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.description, "")

        r = self.client.post(url, self.dish_data(description_ar="d" * 1001))
        self.assertEqual(r.status_code, 200)

        r = self.client.post(url, self.dish_data(description="d" * 1000))
        self.assertEqual(r.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(len(self.item.description), 1000)

    def test_import_flags_long_descriptions(self):
        from . import menu_import
        rows = [
            {"category": "A", "name": "X", "description": "d" * 1000, "price": "5", "available": True},
            {"category": "A", "name": "Y", "description": "d" * 1001, "price": "5", "available": True},
            {"category": "A", "name": "Z", "description": "", "description_ar": "d" * 1001,
             "price": "5", "available": True},
        ]
        results = menu_import.validate_rows(rows)
        self.assertEqual(results[0]["errors"], [])
        self.assertIn("Description is longer than 1000 characters.", results[1]["errors"])
        self.assertIn("Arabic description is longer than 1000 characters.", results[2]["errors"])

class HeaderLinksToMenuTests(TestCase):
    """The coloured bar on customer pages: the logo and name go back to the menu."""

    def setUp(self):
        # Open 24 hours so checkout never depends on the clock.
        self.r = Restaurant.objects.create(
            arabic_enabled=True, name="Header Bowl", subdomain="header-bowl",
            opens_at=clock_time(0, 0), closes_at=clock_time(0, 0),
        )
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains")
        item = MenuItem.objects.create(category=cat, name="Rice Bowl", price=Decimal("10.00"))
        self.client.post("/menu/header-bowl/add/", {"item_id": item.pk, "quantity": 1})
        order = Order.objects.create(restaurant=self.r, customer_name="Sam", phone_number="3135550000")
        self.token = order_views.make_order_token(order)

    def pages(self, prefix=""):
        base = f"{prefix}/menu/header-bowl/"
        return [base + "cart/", base + "checkout/", base + "find-order/", base + "my-orders/", base + f"order/{self.token}/"]

    def assert_header(self, url, menu_url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        self.assertContains(response, f'<a class="brand" href="{menu_url}"', count=1, msg_prefix=url)
        self.assertContains(response, '<span class="brand-name">Header Bowl</span>', msg_prefix=url)

    def test_english_pages_link_to_english_menu(self):
        for url in self.pages():
            self.assert_header(url, "/menu/header-bowl/")

    def test_arabic_pages_link_to_arabic_menu(self):
        self.client.cookies["django_language"] = "ar"
        for url in self.pages("/ar"):
            self.assert_header(url, "/ar/menu/header-bowl/")

    def test_header_shows_first_letter_without_a_logo(self):
        self.assertContains(self.client.get("/menu/header-bowl/cart/"), '<span class="brand-logo" aria-hidden="true">H</span>')

    def test_language_button_appears_once(self):
        response = self.client.get("/menu/header-bowl/checkout/")
        self.assertContains(response, 'name="language" value="ar"', count=1)

    def assert_back_link_on_top(self, url, menu_url, text):
        """A "Back to menu" link sits under the header, above the page title."""
        html = self.client.get(url).content.decode()
        link = f'<a class="back" href="{menu_url}">{text}</a>'
        self.assertIn(link, html, url)
        header_end = html.index("</header>")
        self.assertLess(header_end, html.index(link), url)
        self.assertLess(html.index(link), html.index("<h1"), url)

    def test_back_to_menu_link_at_top_in_english(self):
        for url in self.pages():
            self.assert_back_link_on_top(url, "/menu/header-bowl/", "← Back to menu")

    def test_back_to_menu_link_at_top_in_arabic_points_right(self):
        self.client.cookies["django_language"] = "ar"
        for url in self.pages("/ar"):
            self.assert_back_link_on_top(url, "/ar/menu/header-bowl/", "→ العودة إلى القائمة")


    def footer_pages(self, prefix=""):
        return [f"{prefix}/menu/header-bowl/"] + self.pages(prefix)

    def test_footer_links_to_our_website_in_english(self):
        for url in self.footer_pages():
            response = self.client.get(url)
            self.assertContains(response, "Online ordering by Chefnod", count=1, msg_prefix=url)
            self.assertContains(response, 'href="https://chefnod.com/"', count=1, msg_prefix=url)

    def test_footer_is_arabic_on_arabic_pages(self):
        self.client.cookies["django_language"] = "ar"
        for url in self.footer_pages("/ar"):
            response = self.client.get(url)
            self.assertContains(response, "الطلب عبر الإنترنت بواسطة «حاضر»", count=1, msg_prefix=url)
            self.assertContains(response, 'href="https://chefnod.com/ar/"', count=1, msg_prefix=url)

    @override_settings(BRAND_NAME={"en": "Testname", "ar": "اسم"}, BRAND_DOMAIN="example.com")
    def test_footer_name_and_address_come_from_settings(self):
        response = self.client.get("/menu/header-bowl/")
        self.assertContains(response, "Online ordering by Testname")
        self.assertContains(response, 'href="https://example.com/"')

    def test_kitchen_screen_has_no_footer(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", password="pw"))
        response = self.client.get("/menu/header-bowl/orders/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'class="madeby"')


class LoginLimitTests(TestCase):
    """Too many wrong passwords block further tries for 15 minutes, on both login pages."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.addCleanup(cache.clear)
        User = get_user_model()
        self.cook = User.objects.create_user("cook", password="right-pw-123")
        self.boss = User.objects.create_superuser("boss", password="boss-pw-123")

    def login(self, username, password, url=None, address="10.0.0.1"):
        return self.client.post(url or reverse("login"), {"username": username, "password": password},
                                REMOTE_ADDR=address)

    def test_right_password_works_after_a_few_wrong_ones(self):
        for _ in range(4):
            self.login("cook", "wrong")
        r = self.login("cook", "right-pw-123")
        self.assertEqual(r.status_code, 302)

    def test_five_wrong_passwords_block_even_the_right_one(self):
        for _ in range(5):
            r = self.login("cook", "wrong")
            self.assertNotContains(r, "Too many wrong passwords")
        r = self.login("cook", "right-pw-123")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Too many wrong passwords")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_username_case_does_not_get_around_the_block(self):
        for name in ["cook", "COOK", "Cook", "cOok", "cook "]:
            self.login(name, "wrong")
        self.assertContains(self.login("cook", "right-pw-123"), "Too many wrong passwords")

    def test_block_ends_after_15_minutes(self):
        from django.core.cache import cache
        for _ in range(5):
            self.login("cook", "wrong")
        cache.clear()  # what the cache does by itself when the 15 minutes are up
        self.assertEqual(self.login("cook", "right-pw-123").status_code, 302)

    def test_other_addresses_are_not_blocked(self):
        """A prankster can't lock the cook out from the kitchen tablet."""
        for _ in range(5):
            self.login("cook", "wrong", address="10.0.0.66")
        self.assertEqual(self.login("cook", "right-pw-123", address="10.0.0.1").status_code, 302)

    def test_success_resets_the_count(self):
        for _ in range(4):
            self.login("cook", "wrong")
        self.login("cook", "right-pw-123")
        self.client.logout()
        for _ in range(4):
            self.login("cook", "wrong")
        self.assertEqual(self.login("cook", "right-pw-123").status_code, 302)

    def test_many_usernames_from_one_address_block_that_address(self):
        for n in range(20):
            self.login(f"guess{n}", "wrong")
        self.assertContains(self.login("cook", "right-pw-123"), "Too many wrong passwords")
        # Someone else, elsewhere, is fine.
        self.assertEqual(self.login("cook", "right-pw-123", address="10.0.0.2").status_code, 302)

    def test_admin_login_is_limited_too(self):
        url = reverse("admin:login")
        for _ in range(5):
            self.login("boss", "wrong", url=url)
        r = self.login("boss", "boss-pw-123", url=url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Too many wrong passwords")
        self.assertEqual(self.login("boss", "boss-pw-123", url=url, address="10.0.0.2").status_code, 302)


class FakeOrderLimitTests(TestCase):
    """At most 3 orders waiting per browser, and 10 orders per address in 30 minutes, per restaurant."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.addCleanup(cache.clear)
        # Open 24 hours, so "as soon as possible" works whatever time the tests run.
        self.restaurant = Restaurant.objects.create(
            name="Green Bowl", subdomain="green-bowl", opens_at=time(0, 0), closes_at=time(0, 0), arabic_enabled=True
        )
        self.other = Restaurant.objects.create(
            name="Other", subdomain="other", opens_at=time(0, 0), closes_at=time(0, 0)
        )
        cat = MenuCategory.objects.create(restaurant=self.restaurant, name="Mains", sort_order=1)
        self.item = MenuItem.objects.create(category=cat, name="Soup", price=Decimal("4.00"))
        other_cat = MenuCategory.objects.create(restaurant=self.other, name="Mains", sort_order=1)
        self.other_item = MenuItem.objects.create(category=other_cat, name="Stew", price=Decimal("6.00"))

    def order(self, client=None, address="10.0.0.1", sub="green-bowl", item=None, prefix=""):
        client = client or self.client
        client.post(f"{prefix}/menu/{sub}/add/", {"item_id": (item or self.item).pk, "quantity": 1})
        return client.post(f"{prefix}/menu/{sub}/checkout/", {
            "customer_name": "Ada", "phone_number": "313-555-0100", "pickup_mode": "asap",
        }, REMOTE_ADDR=address)

    def test_three_waiting_orders_then_refused(self):
        for _ in range(3):
            self.assertEqual(self.order().status_code, 302)
        r = self.order()
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "You already have 3 orders waiting")
        self.assertEqual(Order.objects.count(), 3)

    def test_can_order_again_once_one_is_accepted(self):
        for _ in range(3):
            self.order()
        Order.objects.filter(pk=Order.objects.first().pk).update(status="confirmed")
        self.assertEqual(self.order().status_code, 302)
        self.assertEqual(Order.objects.count(), 4)

    def test_waiting_orders_at_another_restaurant_dont_count(self):
        for _ in range(3):
            self.order()
        self.assertEqual(self.order(sub="other", item=self.other_item).status_code, 302)

    def test_ten_orders_per_address_in_30_minutes(self):
        from django.test import Client
        # Each a new browser (as if cookies were cleared), all from one address.
        for _ in range(10):
            self.assertEqual(self.order(client=Client()).status_code, 302)
        r = self.order(client=Client())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Too many orders from this connection")
        self.assertEqual(Order.objects.count(), 10)
        # Another address is fine, and so is the same address at another restaurant.
        self.assertEqual(self.order(client=Client(), address="10.0.0.2").status_code, 302)
        self.assertEqual(self.order(client=Client(), sub="other", item=self.other_item).status_code, 302)

    def test_refused_order_keeps_the_cart(self):
        for _ in range(3):
            self.order()
        self.order()
        r = self.client.get("/menu/green-bowl/cart/")
        self.assertContains(r, "Soup")

    def test_message_in_arabic(self):
        for _ in range(3):
            self.order(prefix="/ar")
        r = self.order(prefix="/ar")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "بانتظار موافقة المطعم")


def huge_png_upload(name="huge.png", size=(8000, 7000)):
    """56 megapixels, but only a few kilobytes as a file (one colour compresses well)."""
    buf = BytesIO()
    Image.new("1", size).save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


class PhotoPixelLimitTests(TestCase):
    """Pictures over 50 megapixels are refused on every owner upload, even when the file is small."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(MEDIA_ROOT=tmp.name)
        override.enable()
        self.addCleanup(override.disable)
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        owner = get_user_model().objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=owner, restaurant=self.a, role="owner")
        self.client.force_login(owner)
        self.cat = MenuCategory.objects.create(restaurant=self.a, name="Mains")
        self.item = MenuItem.objects.create(category=self.cat, name="Soup", price="4.00")

    def test_photos_page_refuses_huge_picture(self):
        url = reverse("dish_photo_set", kwargs={"subdomain": "a", "pk": self.item.pk})
        r = self.client.post(url, {"photo": huge_png_upload()}, follow=True)
        self.assertContains(r, "more than 50 megapixels")
        self.item.refresh_from_db()
        self.assertFalse(self.item.photo)

    def test_photos_page_still_takes_normal_picture(self):
        url = reverse("dish_photo_set", kwargs={"subdomain": "a", "pk": self.item.pk})
        self.client.post(url, {"photo": png_upload()})
        self.item.refresh_from_db()
        self.assertTrue(self.item.photo)

    def test_dish_form_refuses_huge_picture(self):
        url = reverse("dish_edit", kwargs={"subdomain": "a", "pk": self.item.pk})
        r = self.client.post(url, {"name": "Soup", "category": self.cat.pk, "price": "4.00", "description": "",
                                   "available": "on", "photo": huge_png_upload()})
        self.assertContains(r, "more than 50 megapixels")
        self.item.refresh_from_db()
        self.assertFalse(self.item.photo)

    def test_settings_refuse_huge_logo_and_cover(self):
        url = reverse("restaurant_settings", kwargs={"subdomain": "a"})
        data = {"name": "A", "phone": "", "theme_color": "#0e6b57", "tagline": "", **week_data()}
        r = self.client.post(url, {**data, "logo": huge_png_upload(), "cover_image": huge_png_upload("c.png")})
        self.assertContains(r, "more than 50 megapixels", count=2)
        self.a.refresh_from_db()
        self.assertFalse(self.a.logo)
        self.assertFalse(self.a.cover_image)

    def test_exactly_at_the_limit_is_fine(self):
        from .views import photo_has_too_many_pixels
        self.assertFalse(photo_has_too_many_pixels(huge_png_upload(size=(10000, 5000))))
        self.assertTrue(photo_has_too_many_pixels(huge_png_upload(size=(10000, 5001))))


class HostingSettingsTests(TestCase):
    """Pieces added for the hosted site on Railway (client address, upload limit, photos)."""

    def test_client_ip_uses_remote_addr_by_default(self):
        from django.test import RequestFactory
        from .client_ip import client_ip
        request = RequestFactory().get("/", REMOTE_ADDR="10.0.0.5", HTTP_X_REAL_IP="1.2.3.4")
        with self.settings(CLIENT_IP_HEADER=""):
            self.assertEqual(client_ip(request), "10.0.0.5")

    def test_client_ip_reads_the_proxy_header_when_set(self):
        from django.test import RequestFactory
        from .client_ip import client_ip
        request = RequestFactory().get("/", REMOTE_ADDR="100.64.0.2", HTTP_X_REAL_IP="1.2.3.4")
        with self.settings(CLIENT_IP_HEADER="HTTP_X_REAL_IP"):
            self.assertEqual(client_ip(request), "1.2.3.4")

    def test_client_ip_falls_back_when_header_missing(self):
        from django.test import RequestFactory
        from .client_ip import client_ip
        request = RequestFactory().get("/", REMOTE_ADDR="100.64.0.2")
        with self.settings(CLIENT_IP_HEADER="HTTP_X_REAL_IP"):
            self.assertEqual(client_ip(request), "100.64.0.2")

    def test_login_limit_counts_the_real_visitor_behind_the_proxy(self):
        from .login_limits import client_address
        from django.test import RequestFactory
        request = RequestFactory().post("/login/", REMOTE_ADDR="100.64.0.2", HTTP_X_REAL_IP="5.6.7.8")
        with self.settings(CLIENT_IP_HEADER="HTTP_X_REAL_IP"):
            self.assertEqual(client_address(request), "5.6.7.8")

    def test_huge_request_is_refused(self):
        with self.settings(MAX_REQUEST_BYTES=1000):
            response = self.client.post("/login/", data="x" * 2000, content_type="text/plain")
        self.assertEqual(response.status_code, 413)
        self.assertIn("too large", response.content.decode())

    def test_normal_request_is_not_refused(self):
        with self.settings(MAX_REQUEST_BYTES=1000):
            response = self.client.get("/login/")
        self.assertEqual(response.status_code, 200)


class USPhoneNumberTests(TestCase):
    """The site is US-only: +1 is fixed on the page and customers type exactly 10 digits."""

    def setUp(self):
        # Open 24 hours, so "as soon as possible" works whatever time the tests run.
        self.restaurant = Restaurant.objects.create(
            name="Green Bowl", subdomain="green-bowl", opens_at=time(0, 0), closes_at=time(0, 0), arabic_enabled=True
        )
        category = MenuCategory.objects.create(restaurant=self.restaurant, name="Mains", sort_order=1)
        self.item = MenuItem.objects.create(category=category, name="Soup", price=Decimal("4.00"))

    def checkout(self, phone, prefix=""):
        self.client.post(f"{prefix}/menu/green-bowl/add/", {"item_id": self.item.pk, "quantity": 1})
        return self.client.post(f"{prefix}/menu/green-bowl/checkout/", {
            "customer_name": "Ada", "phone_number": phone, "pickup_mode": "asap",
        })

    def test_clean_us_phone_accepts_common_ways_of_typing(self):
        from .forms import clean_us_phone
        for typed in ["3135550123", "313-555-0123", "(313) 555-0123", "313.555.0123",
                      " 313 555 0123 ", "+1 313 555 0123", "1-313-555-0123"]:
            with self.subTest(typed=typed):
                self.assertEqual(clean_us_phone(typed), "(313) 555-0123")

    def test_clean_us_phone_refuses_wrong_numbers(self):
        from django import forms
        from .forms import clean_us_phone
        for typed in ["555-0123", "313555012", "31355501234", "2-313-555-0123",
                      "013 555 0123", "113 555 0123", "313 055 0123", "313 155 0123", "abc"]:
            with self.subTest(typed=typed), self.assertRaises(forms.ValidationError):
                clean_us_phone(typed)

    def test_checkout_saves_the_number_in_one_format(self):
        self.checkout("313.555.0123")
        self.assertEqual(Order.objects.get().phone_number, "(313) 555-0123")

    def test_checkout_refuses_seven_digits(self):
        r = self.checkout("555-0123")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Order.objects.exists())
        self.assertContains(r, "Please enter a 10-digit US phone number")

    def test_checkout_error_in_arabic(self):
        self.client.get("/ar/menu/green-bowl/")
        r = self.checkout("555-0123", prefix="/ar")
        self.assertFalse(Order.objects.exists())
        self.assertContains(r, "يرجى إدخال رقم هاتف أمريكي من 10 أرقام")

    def test_checkout_page_shows_fixed_plus_one(self):
        self.client.post("/menu/green-bowl/add/", {"item_id": self.item.pk, "quantity": 1})
        r = self.client.get("/menu/green-bowl/checkout/")
        self.assertContains(r, '<span class="cc" aria-hidden="true">+1</span>', html=False)
        self.assertContains(r, 'autocomplete="tel-national"')
        self.assertContains(r, 'placeholder="313 555 0123"')

    def test_find_order_page_shows_fixed_plus_one_and_checks_length(self):
        r = self.client.get("/menu/green-bowl/find-order/")
        self.assertContains(r, '<span class="cc" aria-hidden="true">+1</span>', html=False)
        r = self.client.post("/menu/green-bowl/find-order/", {"phone_number": "555-0123"})
        self.assertContains(r, "Please enter a 10-digit US phone number")

    def test_find_order_matches_however_the_number_is_typed(self):
        self.checkout("3135550123")
        order = Order.objects.get()
        r = self.client.post("/menu/green-bowl/find-order/", {"phone_number": "+1 (313) 555-0123"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("/order/", r["Location"])
        self.assertIsNotNone(order)

    def test_kitchen_call_link_has_plus_one(self):
        order = Order.objects.create(restaurant=self.restaurant, customer_name="Ada", phone_number="(313) 555-0123")
        self.assertEqual(order.phone_link, "+13135550123")
        old = Order(phone_number="555-0100")  # a short number saved before this change
        self.assertEqual(old.phone_link, "555-0100")


class PausedAndClosedTests(TestCase):
    """Paused: no ASAP and no times for the rest of the current opening day, until staff press Open.
    Closed: the same, but it ends by itself when the next opening day starts.
    Hours 11:00 AM to 9:00 PM; the clock is fixed on Wed Jan 13, 2027."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from .models import StaffProfile

        self.r = Restaurant.objects.create(
            name="Hours", subdomain="hours", opens_at=clock_time(11, 0), closes_at=clock_time(21, 0)
        )
        cat = MenuCategory.objects.create(restaurant=self.r, name="Mains")
        self.item = MenuItem.objects.create(category=cat, name="Rice Bowl", price=Decimal("10.00"))
        self.kitchen = get_user_model().objects.create_user("kitchen_hours", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.r)
        self.at(2027, 1, 13, 13, 0)
        self.addCleanup(lambda: self.patcher.stop())

    def at(self, y, mo, d, h, mi):
        if hasattr(self, "patcher"):
            self.patcher.stop()
        self.now = detroit(y, mo, d, h, mi)
        self.patcher = mock.patch("django.utils.timezone.now", return_value=self.now)
        self.patcher.start()

    def press(self, status):
        self.client.force_login(self.kitchen)
        r = self.client.post(reverse("set_ordering_status", kwargs={"subdomain": "hours"}), {"ordering_status": status})
        self.client.logout()
        self.r.refresh_from_db()
        return r.json()

    def first_slot(self):
        return pickup_slots.available_slots(self.r, self.now)[0][1][0]

    def place(self, slot):
        self.client.post("/menu/hours/add/", {"item_id": self.item.pk, "quantity": 1})
        return self.client.post("/menu/hours/checkout/", {
            "customer_name": "Sam", "phone_number": "313-555-0100",
            "pickup_mode": "schedule", "pickup_slot": slot,
        })

    # ----- Paused -----
    def test_paused_hides_the_rest_of_today_but_not_tomorrow(self):
        self.assertEqual(self.first_slot(), detroit(2027, 1, 13, 13, 30))  # open: today is fine
        self.press("paused")
        self.assertEqual(self.first_slot(), detroit(2027, 1, 14, 11, 30))
        self.assertFalse(pickup_slots.asap_available(self.r, self.now))

    def test_paused_refuses_a_time_later_today_on_the_server(self):
        self.press("paused")
        r = self.place("2027-01-13T18:00")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Order.objects.count(), 0)
        self.place("2027-01-14T12:00")
        self.assertEqual(Order.objects.count(), 1)

    def test_paused_stays_until_open_is_pressed(self):
        self.press("paused")
        self.at(2027, 1, 14, 13, 0)  # next day, nobody pressed Open
        self.assertEqual(pickup_slots.ordering_mode(self.r, self.now), pickup_slots.PAUSED)
        self.assertEqual(self.first_slot(), detroit(2027, 1, 15, 11, 30))
        self.press("open")
        self.assertEqual(pickup_slots.ordering_mode(self.r, self.now), pickup_slots.OPEN)
        self.assertEqual(self.first_slot(), detroit(2027, 1, 14, 13, 30))

    def test_paused_notice(self):
        self.press("paused")
        r = self.client.get("/menu/hours/")
        self.assertContains(r, "Online orders are paused right now. You can still schedule a pickup for another day.")

    # ----- Closed -----
    def test_closed_ends_at_the_next_opening(self):
        data = self.press("closed")
        self.assertEqual(self.r.closed_until, detroit(2027, 1, 14, 11, 0))
        self.assertEqual(data["ordering_status"], "closed")
        self.assertEqual(data["note"], "Closed for today. Opens again by itself Thu at 11:00 AM.")
        self.assertEqual(self.first_slot(), detroit(2027, 1, 14, 11, 30))
        self.at(2027, 1, 13, 20, 0)
        self.assertEqual(pickup_slots.ordering_mode(self.r, self.now), pickup_slots.CLOSED)
        self.at(2027, 1, 14, 11, 0)
        self.assertEqual(pickup_slots.switch_status(self.r, self.now), "open")
        self.assertEqual(pickup_slots.ordering_mode(self.r, self.now), pickup_slots.OPEN)

    def test_closed_before_opening_closes_the_whole_day(self):
        self.at(2027, 1, 13, 8, 0)
        self.press("closed")
        self.assertEqual(self.r.closed_until, detroit(2027, 1, 14, 11, 0))
        self.assertEqual(self.first_slot(), detroit(2027, 1, 14, 11, 30))

    def test_closed_skips_closed_days(self):
        from .models import ClosedDate, DayHours
        ClosedDate.objects.create(restaurant=self.r, date=dt(2027, 1, 14).date())
        DayHours.objects.create(restaurant=self.r, weekday=4, opens_at=clock_time(12, 0), closes_at=clock_time(20, 0))
        self.press("closed")
        self.assertEqual(self.r.closed_until, detroit(2027, 1, 15, 12, 0))  # Fri, its own hours

    def test_closed_late_at_night_reopens_the_same_evening(self):
        self.r.opens_at, self.r.closes_at = clock_time(17, 0), clock_time(2, 0)
        self.r.save()
        self.at(2027, 1, 13, 1, 0)  # still Tuesday night's opening day
        self.press("closed")
        self.assertEqual(self.r.closed_until, detroit(2027, 1, 13, 17, 0))

    def test_closed_refuses_today_and_shows_notice(self):
        self.press("closed")
        self.assertContains(self.client.get("/menu/hours/"), "We&#x27;re closed for the rest of today")
        self.place("2027-01-13T18:00")
        self.assertEqual(Order.objects.count(), 0)

    def test_pressing_open_or_paused_clears_the_end_time(self):
        self.press("closed")
        self.press("paused")
        self.assertIsNone(self.r.closed_until)
        self.press("closed")
        self.press("open")
        self.assertIsNone(self.r.closed_until)

    def test_closed_from_before_this_change_stays_closed(self):
        Restaurant.objects.filter(pk=self.r.pk).update(ordering_status="closed", closed_until=None)
        self.r.refresh_from_db()
        self.at(2027, 1, 20, 13, 0)
        self.assertEqual(pickup_slots.ordering_mode(self.r, self.now), pickup_slots.CLOSED)
        self.assertEqual(self.first_slot(), detroit(2027, 1, 21, 11, 30))

    # ----- kitchen screen -----
    def test_kitchen_switch_shows_open_once_closed_has_ended(self):
        self.press("closed")
        self.client.force_login(self.kitchen)
        page = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "hours"}))
        self.assertContains(page, 'data-current="closed"')
        self.assertContains(page, "Opens again by itself Thu at 11:00 AM")
        self.at(2027, 1, 14, 11, 5)
        partial = self.client.get(reverse("orders_partial", kwargs={"subdomain": "hours"}))
        self.assertContains(partial, 'data-switch="open"')

    def test_staff_can_still_move_an_order_to_later_today_while_paused(self):
        order = Order.objects.create(restaurant=self.r, customer_name="Sam", phone_number="3135550000")
        self.press("paused")
        self.client.force_login(self.kitchen)
        url = reverse("change_pickup_time", kwargs={"subdomain": "hours", "order_id": order.pk})
        self.assertContains(self.client.get(url), 'value="2027-01-13T18:00"')
        self.client.post(url, {"pickup_slot": "2027-01-13T18:00"})
        order.refresh_from_db()
        self.assertEqual(order.pickup_time, detroit(2027, 1, 13, 18, 0))


class ConfirmNewPickupTimeTests(TestCase):
    """When staff change the pickup time, the customer confirms it or cancels.
    No answer: the order stays, and the kitchen card says so, so staff can call."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from .models import StaffProfile
        from .views import make_order_token

        # Open 24 hours, so there are always slots whatever time the tests run.
        self.r = Restaurant.objects.create(
            name="Call Bowl", subdomain="call-bowl", opens_at=clock_time(0, 0), closes_at=clock_time(0, 0),
            arabic_enabled=True,
        )
        self.kitchen = get_user_model().objects.create_user("kitchen_confirm", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.r)
        groups = pickup_slots.available_slots(self.r)
        self.slot = groups[1][1][4]
        self.order = Order.objects.create(restaurant=self.r, customer_name="Sam", phone_number="(313) 555-0000")
        self.token = make_order_token(self.order)
        self.status_url = f"/menu/call-bowl/order/{self.token}/"

    def staff_change(self, slot=None):
        self.client.force_login(self.kitchen)
        url = reverse("change_pickup_time", kwargs={"subdomain": "call-bowl", "order_id": self.order.pk})
        self.client.post(url, {"pickup_slot": pickup_slots.slot_value(slot or self.slot)})
        self.client.logout()
        self.order.refresh_from_db()

    def data(self):
        return self.client.get(self.status_url + "data/").json()

    def kitchen_page(self):
        self.client.force_login(self.kitchen)
        r = self.client.get(reverse("orders_partial", kwargs={"subdomain": "call-bowl"}))
        self.client.logout()
        return r

    def test_no_question_before_any_change(self):
        self.assertFalse(self.data()["confirm_time"])
        self.assertTrue(self.data()["can_cancel"])

    def test_change_asks_the_customer(self):
        self.staff_change()
        self.assertIsNotNone(self.order.time_change_asked_at)
        self.assertTrue(self.order.waiting_for_time_confirm)
        d = self.data()
        self.assertTrue(d["confirm_time"])
        self.assertFalse(d["can_cancel"])  # the confirm box has its own Cancel button
        page = self.client.get(self.status_url)
        self.assertContains(page, "Please confirm the new time, or cancel your order.")
        self.assertContains(page, "Confirm new time")
        self.assertNotContains(page, "{#")  # no template comment leaking onto the page

    def test_confirm(self):
        self.staff_change()
        r = self.client.post(self.status_url + "confirm-time/", follow=True)
        self.assertContains(r, "You confirmed the new pickup time")
        self.order.refresh_from_db()
        self.assertIsNotNone(self.order.time_change_confirmed_at)
        self.assertFalse(self.data()["confirm_time"])
        self.assertContains(self.kitchen_page(), "Customer confirmed the new time.")

    def test_confirm_without_a_change_does_nothing(self):
        self.client.post(self.status_url + "confirm-time/")
        self.order.refresh_from_db()
        self.assertIsNone(self.order.time_change_confirmed_at)

    def test_cancel_works_even_after_accept_while_waiting(self):
        Order.objects.filter(pk=self.order.pk).update(status="confirmed")
        self.staff_change()
        self.client.post(self.status_url + "cancel/")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")
        self.assertTrue(self.order.cancelled_by_customer)

    def test_accepted_order_cannot_be_cancelled_once_time_is_confirmed(self):
        Order.objects.filter(pk=self.order.pk).update(status="confirmed")
        self.staff_change()
        self.client.post(self.status_url + "confirm-time/")
        self.client.post(self.status_url + "cancel/")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "confirmed")

    def test_no_answer_keeps_the_order_and_tells_the_kitchen(self):
        self.staff_change()
        self.assertEqual(self.order.status, "pending")
        self.assertContains(self.kitchen_page(), "New time not confirmed by the customer yet")

    def test_a_second_change_asks_again(self):
        self.staff_change()
        self.client.post(self.status_url + "confirm-time/")
        other = pickup_slots.available_slots(self.r)[2][1][6]
        self.staff_change(other)
        self.assertIsNone(self.order.time_change_confirmed_at)
        self.assertTrue(self.data()["confirm_time"])

    def test_finished_order_no_longer_asks(self):
        self.staff_change()
        Order.objects.filter(pk=self.order.pk).update(status="collected")
        self.assertFalse(self.data()["confirm_time"])
        self.client.post(self.status_url + "confirm-time/")
        self.order.refresh_from_db()
        self.assertIsNone(self.order.time_change_confirmed_at)

    def test_arabic(self):
        self.staff_change()
        page = self.client.get(f"/ar/menu/call-bowl/order/{self.token}/")
        self.assertContains(page, "يرجى تأكيد الموعد الجديد أو إلغاء طلبك.")
        self.assertContains(page, "تأكيد الموعد الجديد")


class StaffAccountabilityTests(TestCase):
    """Every staff action on an order is saved with who did it and when, and shown on the card.
    Owners can log out all devices."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from .models import StaffProfile
        from .views import make_order_token

        User = get_user_model()
        # Open 24 hours, so there are always slots whatever time the tests run.
        self.r = Restaurant.objects.create(
            name="Log Bowl", subdomain="log-bowl", opens_at=clock_time(0, 0), closes_at=clock_time(0, 0))
        self.other = Restaurant.objects.create(name="Other", subdomain="other")
        self.cook = User.objects.create_user("cook", password="pw12345!", first_name="Sam", last_name="Lee")
        StaffProfile.objects.create(user=self.cook, restaurant=self.r)
        self.owner = User.objects.create_user("boss", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.r, role="owner")
        self.elsewhere = User.objects.create_user("elsewhere", password="pw12345!")
        StaffProfile.objects.create(user=self.elsewhere, restaurant=self.other)
        self.order = Order.objects.create(restaurant=self.r, customer_name="Ada", phone_number="(313) 555-0000")
        self.token = make_order_token(self.order)

    def url(self, name, **kw):
        return reverse(name, kwargs={"subdomain": "log-bowl", **kw})

    def events(self):
        return [(e.action, e.who, e.detail) for e in self.order.events.all()]

    def as_cook(self):
        self.client.force_login(self.cook)

    # ----- who did what -----
    def test_accept_ready_collected_are_recorded(self):
        self.as_cook()
        self.client.post(self.url("update_order_status", order_id=self.order.pk), {"status": "confirmed", "wait_minutes": 30})
        self.client.post(self.url("update_order_status", order_id=self.order.pk), {"status": "ready"})
        self.client.post(self.url("update_order_status", order_id=self.order.pk), {"status": "collected"})
        self.assertEqual(self.events(), [
            ("accepted", "Sam Lee", "ready in 30 min"), ("ready", "Sam Lee", ""), ("collected", "Sam Lee", ""),
        ])
        self.assertEqual(self.order.events.first().user, self.cook)

    def test_reject_records_the_reason(self):
        self.as_cook()
        self.client.post(self.url("update_order_status", order_id=self.order.pk),
                         {"status": "cancelled", "rejection_reason": "Out of rice"})
        self.assertEqual(self.events(), [("rejected", "Sam Lee", "Out of rice")])

    def test_refused_move_records_nothing(self):
        self.as_cook()
        self.client.post(self.url("update_order_status", order_id=self.order.pk), {"status": "collected"})
        self.assertEqual(self.events(), [])

    def test_username_when_no_full_name(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("update_order_status", order_id=self.order.pk), {"status": "confirmed", "wait_minutes": 15})
        self.assertEqual(self.events()[0][1], "boss")

    def test_delay_and_new_pickup_time_are_recorded(self):
        self.as_cook()
        self.client.post(self.url("update_order_status", order_id=self.order.pk), {"status": "confirmed", "wait_minutes": 15})
        self.client.post(self.url("delay_order", order_id=self.order.pk))
        slot = pickup_slots.available_slots(self.r)[1][1][4]
        self.client.post(self.url("change_pickup_time", order_id=self.order.pk), {"pickup_slot": pickup_slots.slot_value(slot)})
        actions = [a for a, _w, _d in self.events()]
        self.assertEqual(actions, ["accepted", "delayed", "time_changed"])
        self.assertTrue(self.events()[1][2].startswith("now ready at "))
        self.assertTrue(self.events()[2][2].startswith("to "))

    def test_customer_cancel_and_confirm_are_recorded_as_customer(self):
        self.as_cook()
        slot = pickup_slots.available_slots(self.r)[1][1][4]
        self.client.post(self.url("change_pickup_time", order_id=self.order.pk), {"pickup_slot": pickup_slots.slot_value(slot)})
        self.client.logout()
        self.client.post(f"/menu/log-bowl/order/{self.token}/confirm-time/")
        self.client.post(f"/menu/log-bowl/order/{self.token}/cancel/")
        self.assertEqual([(a, w) for a, w, _d in self.events()][1:], [
            ("customer_confirmed_time", "Customer"), ("customer_cancelled", "Customer"),
        ])
        self.as_cook()
        self.client.post(self.url("note_cancelled_order", order_id=self.order.pk))
        self.assertEqual(self.events()[-1][:2], ("noted", "Sam Lee"))

    def test_kitchen_card_and_history_show_the_log(self):
        self.as_cook()
        self.client.post(self.url("update_order_status", order_id=self.order.pk), {"status": "confirmed", "wait_minutes": 30})
        card = self.client.get(self.url("orders_partial"))
        self.assertContains(card, "Accepted by <strong>Sam Lee</strong> (<bdi>ready in 30 min</bdi>)", html=False)
        self.client.post(self.url("update_order_status", order_id=self.order.pk), {"status": "cancelled", "rejection_reason": "Closed early"})
        self.client.force_login(self.owner)
        history = self.client.get(self.url("order_history"))
        self.assertContains(history, "Rejected by <strong>Sam Lee</strong> (<bdi>Closed early</bdi>)", html=False)

    # ----- log out all devices -----
    def test_log_out_all_devices(self):
        cook_browser = self.client_class()
        cook_browser.post("/login/", {"username": "cook", "password": "pw12345!"})
        self.assertEqual(cook_browser.get(self.url("restaurant_orders")).status_code, 200)
        other_browser = self.client_class()
        other_browser.post("/login/", {"username": "elsewhere", "password": "pw12345!"})

        self.client.post("/login/", {"username": "boss", "password": "pw12345!"})
        page = self.client.get(self.url("log_out_devices"))
        self.assertContains(page, "Sam Lee (Kitchen staff)")
        r = self.client.post(self.url("log_out_devices"), follow=True)
        self.assertContains(r, "Everyone else was logged out")

        # The cook is logged out on the next page load (the kitchen screen refreshes every 5 seconds).
        r = cook_browser.get(self.url("orders_partial"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login/", r["Location"])
        self.assertEqual(cook_browser.get(self.url("restaurant_orders")).status_code, 302)
        # Logging in again works.
        cook_browser.post("/login/", {"username": "cook", "password": "pw12345!"})
        self.assertEqual(cook_browser.get(self.url("restaurant_orders")).status_code, 200)
        # The owner stays logged in here; other restaurants aren't touched.
        self.assertEqual(self.client.get(self.url("restaurant_orders")).status_code, 200)
        self.assertEqual(other_browser.get(reverse("restaurant_orders", kwargs={"subdomain": "other"})).status_code, 200)

    def test_logins_from_before_the_feature_keep_working(self):
        self.as_cook()  # force_login doesn't save a version number, like a login from before this change
        self.assertEqual(self.client.get(self.url("restaurant_orders")).status_code, 200)

    def test_kitchen_staff_cannot_log_everyone_out(self):
        self.as_cook()
        self.assertEqual(self.client.post(self.url("log_out_devices")).status_code, 403)
        from .models import StaffProfile
        self.assertEqual(StaffProfile.objects.get(user=self.owner).session_version, 0)

    def test_owner_menu_links_to_it(self):
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(self.url("restaurant_orders")), "Log out all devices")


class NewOrderAlarmTests(TestCase):
    """The kitchen screen keeps alarming while any order waits for Accept or Reject,
    and escalates (red card, faster louder chime) after ALERT_ESCALATE_MINUTES."""

    def setUp(self):
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        User = get_user_model()
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)
        self.client.force_login(self.kitchen)

    def order(self, **kw):
        return Order.objects.create(restaurant=self.a, customer_name="Sam", phone_number="3135550000", **kw)

    def age(self, order, minutes):
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(minutes=minutes))

    def screen(self):
        return self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))

    def partial(self):
        return self.client.get(reverse("orders_partial", kwargs={"subdomain": "a"}))

    def test_no_banner_when_nothing_is_waiting(self):
        r = self.screen()
        self.assertNotContains(r, 'id="new-alert"')
        self.assertContains(r, 'data-urgent-ids=""')

    def test_banner_counts_waiting_orders_and_links_to_the_first(self):
        first = self.order()
        self.order()
        r = self.partial()
        self.assertContains(r, "2 new orders are waiting")
        self.assertContains(r, 'href="#order-%d"' % first.pk)
        self.assertContains(r, 'id="order-%d"' % first.pk)
        self.assertContains(r, "panel pending alerting")

    def test_one_order_uses_singular_wording(self):
        self.order()
        self.assertContains(self.partial(), "1 new order is waiting")

    def test_fresh_order_is_not_urgent(self):
        self.order()
        r = self.partial()
        self.assertContains(r, 'data-urgent-ids=""')
        self.assertNotContains(r, "Waiting over 2 minutes")

    def test_order_waiting_over_two_minutes_turns_urgent(self):
        o = self.order()
        self.age(o, 3)
        r = self.partial()
        self.assertContains(r, 'data-urgent-ids="%d"' % o.pk)
        self.assertContains(r, "new-alert urgent")
        self.assertContains(r, "alerting urgent")
        self.assertContains(r, "Waiting over 2 minutes. Please accept or reject.")

    def test_accepting_stops_the_alarm(self):
        o = self.order()
        self.age(o, 3)
        self.client.post(
            reverse("update_order_status", kwargs={"subdomain": "a", "order_id": o.pk}),
            {"status": "confirmed", "wait_minutes": "15"},
        )
        o.refresh_from_db()
        self.assertEqual(o.status, "confirmed")
        r = self.partial()
        self.assertNotContains(r, 'id="new-alert"')
        self.assertNotContains(r, "alerting")
        self.assertContains(r, 'data-pending-ids=""')

    def test_rejecting_stops_the_alarm(self):
        o = self.order()
        self.client.post(
            reverse("update_order_status", kwargs={"subdomain": "a", "order_id": o.pk}),
            {"status": "cancelled", "rejection_reason": "Sold out"},
        )
        self.assertNotContains(self.partial(), 'id="new-alert"')

    def test_new_scheduled_order_far_ahead_also_alarms(self):
        o = self.order(pickup_time=timezone.now() + timedelta(days=1))
        self.age(o, 5)
        r = self.partial()
        self.assertContains(r, "1 new order is waiting")
        self.assertContains(r, 'data-urgent-ids="%d"' % o.pk)

    def test_customer_cancel_does_not_alarm(self):
        self.order(status="cancelled", rejection_reason=Order.CANCELLED_BY_CUSTOMER)
        self.assertNotContains(self.partial(), 'id="new-alert"')

    def test_other_restaurants_orders_do_not_alarm(self):
        b = Restaurant.objects.create(name="B", subdomain="b")
        Order.objects.create(restaurant=b, customer_name="Lee", phone_number="3135550001")
        self.assertNotContains(self.partial(), 'id="new-alert"')

    def test_screen_has_repeating_alarm_script(self):
        r = self.screen()
        self.assertContains(r, "RING_EVERY_MS = 5000")
        self.assertContains(r, "RING_EVERY_URGENT_MS = 2500")


class OwnerStaffPageTests(TestCase):
    """Owners add kitchen logins, set new passwords and switch logins off, without the admin."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from .models import StaffProfile

        User = get_user_model()
        self.r = Restaurant.objects.create(name="Staff Bowl", subdomain="staff-bowl")
        self.other = Restaurant.objects.create(name="Other", subdomain="other")
        self.owner = User.objects.create_user("boss", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.r, role="owner")
        self.co_owner = User.objects.create_user("boss2", password="pw12345!")
        self.co_owner_profile = StaffProfile.objects.create(user=self.co_owner, restaurant=self.r, role="owner")
        self.cook = User.objects.create_user("cook", password="pw12345!", first_name="Sam")
        self.cook_profile = StaffProfile.objects.create(user=self.cook, restaurant=self.r)
        self.far_cook = User.objects.create_user("farcook", password="pw12345!")
        self.far_profile = StaffProfile.objects.create(user=self.far_cook, restaurant=self.other)
        self.url = reverse("staff_page", kwargs={"subdomain": "staff-bowl"})

    def add(self, **extra):
        data = {"first_name": "Kim", "last_name": "Ng", "username": "kim.ng",
                "password1": "Bowl-kitchen-77", "password2": "Bowl-kitchen-77"}
        data.update(extra)
        return self.client.post(self.url, data)

    def test_owner_sees_the_page_and_menu_link(self):
        self.client.force_login(self.owner)
        r = self.client.get(self.url)
        self.assertContains(r, "Staff logins")
        self.assertContains(r, "Sam")
        self.assertNotContains(r, "farcook")
        orders = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "staff-bowl"}))
        self.assertContains(orders, "Staff logins")

    def test_kitchen_staff_cannot_open_it(self):
        self.client.force_login(self.cook)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.add().status_code, 403)

    def test_add_kitchen_login(self):
        from django.contrib.auth import get_user_model
        self.client.force_login(self.owner)
        r = self.add()
        self.assertEqual(r.status_code, 302)
        user = get_user_model().objects.get(username="kim.ng")
        self.assertEqual(user.get_full_name(), "Kim Ng")
        self.assertEqual(user.staff_profile.restaurant, self.r)
        self.assertEqual(user.staff_profile.role, "kitchen")
        self.assertFalse(user.is_staff)
        self.client.logout()
        self.assertTrue(self.client.login(username="kim.ng", password="Bowl-kitchen-77"))
        self.assertEqual(self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "staff-bowl"})).status_code, 200)

    def test_add_refuses_bad_input(self):
        self.client.force_login(self.owner)
        self.assertContains(self.add(username="COOK"), "That username is taken", status_code=400)
        self.assertContains(self.add(username="kim ng"), "no spaces", status_code=400)
        self.assertContains(self.add(password2="different-77x"), "The two passwords are different", status_code=400)
        self.assertContains(self.add(password1="12345678", password2="12345678"), "too common", status_code=400)
        from django.contrib.auth import get_user_model
        self.assertFalse(get_user_model().objects.filter(username="kim.ng").exists())

    def test_new_password_for_kitchen_staff(self):
        cook_browser = self.client_class()
        cook_browser.force_login(self.cook)
        self.client.force_login(self.owner)
        url = reverse("staff_password", kwargs={"subdomain": "staff-bowl", "pk": self.cook_profile.pk})
        self.assertContains(self.client.get(url), "New password for Sam")
        r = self.client.post(url, {"password1": "Fresh-rice-2027", "password2": "Fresh-rice-2027"})
        self.assertEqual(r.status_code, 302)
        self.cook.refresh_from_db()
        self.assertTrue(self.cook.check_password("Fresh-rice-2027"))
        # The cook's old login has ended.
        self.assertEqual(cook_browser.get(reverse("restaurant_orders", kwargs={"subdomain": "staff-bowl"})).status_code, 302)

    def test_owner_changes_own_password_and_stays_logged_in(self):
        self.client.force_login(self.owner)
        owner_profile = self.owner.staff_profile
        url = reverse("staff_password", kwargs={"subdomain": "staff-bowl", "pk": owner_profile.pk})
        self.client.post(url, {"password1": "Owner-new-pass-9", "password2": "Owner-new-pass-9"})
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.check_password("Owner-new-pass-9"))
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_cannot_touch_another_owner_or_another_restaurant(self):
        self.client.force_login(self.owner)
        for profile, code in ((self.co_owner_profile, 403), (self.far_profile, 404)):
            url = reverse("staff_password", kwargs={"subdomain": "staff-bowl", "pk": profile.pk})
            self.assertEqual(self.client.get(url).status_code, code)
            url = reverse("staff_set_active", kwargs={"subdomain": "staff-bowl", "pk": profile.pk})
            self.assertEqual(self.client.post(url, {"active": "0"}).status_code, code)
        self.co_owner.refresh_from_db()
        self.assertTrue(self.co_owner.is_active)

    def test_cannot_switch_yourself_off(self):
        self.client.force_login(self.owner)
        url = reverse("staff_set_active", kwargs={"subdomain": "staff-bowl", "pk": self.owner.staff_profile.pk})
        self.assertEqual(self.client.post(url, {"active": "0"}).status_code, 403)

    def test_switch_off_and_on(self):
        cook_browser = self.client_class()
        cook_browser.force_login(self.cook)
        self.client.force_login(self.owner)
        url = reverse("staff_set_active", kwargs={"subdomain": "staff-bowl", "pk": self.cook_profile.pk})
        r = self.client.post(url, {"active": "0"}, follow=True)
        self.assertContains(r, "is switched off")
        self.assertContains(r, "Switched off")
        self.cook.refresh_from_db()
        self.assertFalse(self.cook.is_active)
        orders = reverse("restaurant_orders", kwargs={"subdomain": "staff-bowl"})
        self.assertEqual(cook_browser.get(orders).status_code, 302)  # logged out now
        self.assertFalse(cook_browser.login(username="cook", password="pw12345!"))
        self.client.post(url, {"active": "1"})
        self.assertTrue(cook_browser.login(username="cook", password="pw12345!"))


# ---- The Django admin can live at a hard-to-guess address (DJANGO_ADMIN_URL) ----

import importlib.util
import sys

from django.core.exceptions import ImproperlyConfigured
from django.urls import clear_url_caches

from django.conf import settings

from config.settings import clean_admin_url


def load_urls_with_admin_at(admin_url):
    """Load a fresh copy of config/urls.py as if DJANGO_ADMIN_URL were admin_url."""
    name = "config.urls_moved_admin_test"
    spec = importlib.util.spec_from_file_location(name, settings.BASE_DIR / "config" / "urls.py")
    module = importlib.util.module_from_spec(spec)
    with override_settings(ADMIN_URL=admin_url):
        spec.loader.exec_module(module)
    sys.modules[name] = module
    return name


class AdminAddressTests(TestCase):
    def test_clean_admin_url(self):
        self.assertEqual(clean_admin_url(None), "admin/")
        self.assertEqual(clean_admin_url(""), "admin/")
        self.assertEqual(clean_admin_url("  "), "admin/")
        self.assertEqual(clean_admin_url("manage-k7q2"), "manage-k7q2/")
        self.assertEqual(clean_admin_url("/manage-k7q2/"), "manage-k7q2/")
        self.assertEqual(clean_admin_url("back_office"), "back_office/")
        for bad in ("a b", "a/b", "a.b", "admin?x", "إدارة"):
            with self.assertRaises(ImproperlyConfigured):
                clean_admin_url(bad)

    def test_moved_admin_works_and_old_address_is_gone(self):
        Restaurant.objects.create(name="A", subdomain="a")
        boss = get_user_model().objects.create_superuser("boss", password="pw12345!")
        urlconf = load_urls_with_admin_at("manage-k7q2/")
        self.addCleanup(clear_url_caches)
        with override_settings(ROOT_URLCONF=urlconf):
            clear_url_caches()
            # Logged out: the new address sends you to its own login page.
            r = self.client.get("/manage-k7q2/")
            self.assertEqual(r.status_code, 302)
            self.assertTrue(r["Location"].startswith("/manage-k7q2/login/"))
            # The old address is just "not found".
            self.assertEqual(self.client.get("/admin/").status_code, 404)
            self.assertEqual(self.client.get("/admin/login/").status_code, 404)
            # The superuser's links follow the new address.
            self.client.force_login(boss)
            self.assertEqual(self.client.get("/manage-k7q2/").status_code, 200)
            r = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))
            self.assertContains(r, 'href="/manage-k7q2/"')
            self.assertNotContains(r, 'href="/admin/"')

import json

from django.contrib.staticfiles import finders


class KitchenAppInstallTests(TestCase):
    """The kitchen screen can be installed like an app: a manifest per restaurant,
    icons, a small service worker, and the tags on the kitchen page that point to them."""

    def setUp(self):
        self.a = Restaurant.objects.create(name="Green Bowl", subdomain="green-bowl", theme_color="#123456")
        User = get_user_model()
        self.kitchen = User.objects.create_user("kitchen_gb", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)

    def manifest(self, subdomain="green-bowl"):
        return self.client.get(reverse("kitchen_manifest", kwargs={"subdomain": subdomain}))

    def test_manifest_describes_this_restaurants_kitchen_app(self):
        r = self.manifest()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/manifest+json")
        data = json.loads(r.content)
        orders = reverse("restaurant_orders", kwargs={"subdomain": "green-bowl"})
        self.assertEqual(data["name"], "Green Bowl Kitchen")
        self.assertEqual(data["short_name"], "Green Bowl")
        self.assertEqual(data["start_url"], orders)
        self.assertEqual(data["id"], orders)
        self.assertEqual(data["scope"], "/")
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(data["theme_color"], "#123456")

    def test_manifest_needs_no_login(self):
        # Browsers fetch the manifest without the login cookie.
        self.assertEqual(self.manifest().status_code, 200)

    def test_unknown_restaurant_has_no_manifest(self):
        self.assertEqual(self.manifest("nope").status_code, 404)

    def test_long_names_are_shortened_for_the_home_screen(self):
        self.a.name = "The Very Long Restaurant Name"
        self.a.save()
        data = json.loads(self.manifest().content)
        self.assertEqual(data["short_name"], "The Very Lon")
        self.assertEqual(data["name"], "The Very Long Restaurant Name Kitchen")

    @override_settings(APP_BRAND_NAME="Bashir Test")
    def test_brand_name_comes_from_settings(self):
        data = json.loads(self.manifest().content)
        self.assertIn("Bashir Test", data["description"])

    def test_icons_exist_with_the_sizes_the_manifest_promises(self):
        data = json.loads(self.manifest().content)
        purposes = {icon["purpose"] for icon in data["icons"]}
        self.assertEqual(purposes, {"any", "maskable"})
        for icon in data["icons"] + [{"src": "/static/ordering/app/apple-touch-icon.png", "sizes": "180x180"}]:
            path = finders.find(icon["src"].removeprefix("/static/"))
            self.assertIsNotNone(path, icon["src"])
            with Image.open(path) as im:
                self.assertEqual("%dx%d" % im.size, icon["sizes"])

    def test_service_worker_is_javascript_from_the_site_root(self):
        r = self.client.get("/kitchen-sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r["Content-Type"].startswith("text/javascript"))
        self.assertIn("no-cache", r["Cache-Control"])

    def test_service_worker_never_stores_orders(self):
        js = self.client.get("/kitchen-sw.js").content.decode()
        # Only page openings are handled; the 5-second order refresh goes straight to the server.
        self.assertIn('event.request.mode !== "navigate"', js)
        self.assertNotIn("caches.", js)

    def test_kitchen_page_links_the_manifest_and_registers_the_worker(self):
        self.client.force_login(self.kitchen)
        r = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "green-bowl"}))
        self.assertContains(r, '<link rel="manifest" href="/menu/green-bowl/orders/app.webmanifest">', html=False)
        self.assertContains(r, '<meta name="theme-color" content="#123456">')
        self.assertContains(r, 'rel="apple-touch-icon"')
        self.assertContains(r, 'navigator.serviceWorker.register("/kitchen-sw.js"')
        self.assertContains(r, 'scope: "/menu/green-bowl/orders/"')

    def test_kitchen_page_still_needs_a_login(self):
        r = self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "green-bowl"}))
        self.assertEqual(r.status_code, 302)

    def test_customer_menu_is_not_an_installable_kitchen_app(self):
        r = self.client.get(reverse("menu", kwargs={"subdomain": "green-bowl"}))
        self.assertNotContains(r, 'rel="manifest"')
        self.assertNotContains(r, "kitchen-sw.js")


class KitchenTabletReliabilityTests(TestCase):
    """Keep-screen-on switch and the red banner shown while the browser blocks sound."""

    def setUp(self):
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        User = get_user_model()
        self.kitchen = User.objects.create_user("kitchen_awake", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)
        self.client.force_login(self.kitchen)

    def screen(self):
        return self.client.get(reverse("restaurant_orders", kwargs={"subdomain": "a"}))

    def test_keep_screen_on_switch_is_there_but_hidden_until_the_browser_supports_it(self):
        self.assertContains(self.screen(), '<button id="awake" class="hbtn" type="button" hidden>')

    def test_screen_lock_is_asked_for_again_when_the_page_comes_back(self):
        r = self.screen()
        self.assertContains(r, 'navigator.wakeLock.request("screen")')
        self.assertContains(r, 'document.addEventListener("visibilitychange", holdScreen)')
        self.assertContains(r, 'localStorage.getItem("kitchenAwake")')

    def test_red_sound_banner_shows_whenever_sound_is_blocked(self):
        r = self.screen()
        self.assertContains(r, "The browser has blocked sound for new orders. Tap here to turn it back on.")
        self.assertContains(r, "background: #b00020")
        # Not only before the first tap: also when sound stops after the tablet slept.
        self.assertContains(r, 'audioCtx.state === "running"')
        self.assertContains(r, "audioCtx.onstatechange = renderSound")
