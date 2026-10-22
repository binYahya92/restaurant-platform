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
