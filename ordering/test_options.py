"""Tests for dish add-ons and options (option groups and their choices)."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from .models import MenuCategory, MenuItem, OptionChoice, OptionGroup, Restaurant, StaffProfile


def group_post(name="Spice level", required=True, max_choices=1, choices=(), items=(), existing=(), **extra):
    """The data the option group page sends.

    choices: (name, price, available) for new rows.
    existing: (choice, name, price, available, delete) for rows already saved.
    """
    data = {"name": name, "max_choices": str(max_choices), "items": [str(i.pk) for i in items]}
    if required:
        data["required"] = "on"
    rows = []
    for choice, cname, price, available, delete in existing:
        rows.append({"id": str(choice.pk), "name": cname, "price": price, "available": available, "DELETE": delete})
    for cname, price, available in choices:
        rows.append({"id": "", "name": cname, "price": price, "available": available, "DELETE": False})
    data["choices-TOTAL_FORMS"] = str(len(rows))
    data["choices-INITIAL_FORMS"] = str(len(existing))
    data["choices-MIN_NUM_FORMS"] = "0"
    data["choices-MAX_NUM_FORMS"] = "1000"
    for n, row in enumerate(rows):
        data[f"choices-{n}-id"] = row["id"]
        data[f"choices-{n}-name"] = row["name"]
        data[f"choices-{n}-price"] = row["price"]
        if row["available"]:
            data[f"choices-{n}-available"] = "on"
        if row["DELETE"]:
            data[f"choices-{n}-DELETE"] = "on"
    data.update(extra)
    return data


class OptionGroupOwnerTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = Restaurant.objects.create(name="A", subdomain="a")
        self.b = Restaurant.objects.create(name="B", subdomain="b")
        mains = MenuCategory.objects.create(restaurant=self.a, name="Momo")
        self.chicken = MenuItem.objects.create(category=mains, name="Chicken Momo", price="11.99")
        self.beef = MenuItem.objects.create(category=mains, name="Beef Momo", price="12.99")
        self.other_dish = MenuItem.objects.create(
            category=MenuCategory.objects.create(restaurant=self.b, name="Mains"), name="Stew", price="6.00")
        self.owner = User.objects.create_user("owner_a", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.a, role="owner")
        self.kitchen = User.objects.create_user("kitchen_a", password="pw12345!")
        StaffProfile.objects.create(user=self.kitchen, restaurant=self.a)
        self.other_owner = User.objects.create_user("owner_b", password="pw12345!")
        StaffProfile.objects.create(user=self.other_owner, restaurant=self.b, role="owner")

    def url(self, name, pk=None, sub="a"):
        kwargs = {"subdomain": sub}
        if pk:
            kwargs["pk"] = pk
        return reverse(name, kwargs=kwargs)

    def make_group(self, name="Spice level", restaurant=None, **kwargs):
        group = OptionGroup.objects.create(restaurant=restaurant or self.a, name=name, **kwargs)
        return group

    # Who can do what

    def test_anonymous_goes_to_login(self):
        self.assertEqual(self.client.get(self.url("option_groups")).status_code, 302)

    def test_kitchen_staff_cannot_use_option_pages(self):
        group = self.make_group()
        self.client.force_login(self.kitchen)
        self.assertEqual(self.client.get(self.url("option_groups")).status_code, 403)
        self.assertEqual(self.client.get(self.url("option_group_add")).status_code, 403)
        self.assertEqual(self.client.post(self.url("option_group_add"), group_post(choices=[("Mild", "0", True)])).status_code, 403)
        self.assertEqual(self.client.post(self.url("option_group_edit", group.pk), group_post(name="X")).status_code, 403)
        self.assertEqual(self.client.post(self.url("option_group_delete", group.pk)).status_code, 403)
        self.assertEqual(self.client.post(self.url("option_group_move", group.pk), {"direction": "up"}).status_code, 403)
        self.assertEqual(OptionGroup.objects.count(), 1)
        self.assertEqual(OptionGroup.objects.get().name, "Spice level")

    def test_kitchen_staff_menu_page_has_no_options_link(self):
        self.client.force_login(self.kitchen)
        r = self.client.get(self.url("menu_availability"))
        self.assertNotContains(r, self.url("option_groups"))

    def test_owner_cannot_touch_another_restaurants_group(self):
        theirs = self.make_group(restaurant=self.b)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url("option_group_edit", theirs.pk)).status_code, 404)
        self.assertEqual(self.client.post(self.url("option_group_delete", theirs.pk)).status_code, 404)
        self.assertEqual(self.client.post(self.url("option_group_move", theirs.pk), {"direction": "up"}).status_code, 404)
        # Their own subdomain is closed to this owner.
        self.assertEqual(self.client.get(self.url("option_groups", sub="b")).status_code, 403)
        self.assertTrue(OptionGroup.objects.filter(pk=theirs.pk).exists())

    # Viewing

    def test_list_shows_groups_choices_and_dishes(self):
        group = self.make_group(required=True, max_choices=1)
        OptionChoice.objects.create(group=group, name="Mild")
        OptionChoice.objects.create(group=group, name="Extra hot", price="0.50", available=False)
        group.items.add(self.chicken)
        extras = self.make_group(name="Extras", max_choices=3)
        self.make_group(name="Their group", restaurant=self.b)
        self.client.force_login(self.owner)
        r = self.client.get(self.url("option_groups"))
        self.assertContains(r, "Spice level")
        self.assertContains(r, "Required, pick 1")
        self.assertContains(r, "Optional, up to 3")
        self.assertContains(r, "Mild")
        self.assertContains(r, "+$0.50")
        self.assertContains(r, "Sold out")
        self.assertContains(r, "Chicken Momo")
        self.assertContains(r, "Not on any dish yet")
        self.assertNotContains(r, "Their group")
        self.assertContains(r, f'id="group-{extras.pk}"')

    def test_empty_list_explains_what_to_do(self):
        self.client.force_login(self.owner)
        r = self.client.get(self.url("option_groups"))
        self.assertContains(r, "No option groups yet")

    def test_owner_menu_page_links_to_options_and_shows_dish_groups(self):
        group = self.make_group()
        group.items.add(self.chicken)
        self.client.force_login(self.owner)
        r = self.client.get(self.url("menu_availability"))
        self.assertContains(r, self.url("option_groups"))
        self.assertContains(r, "Options: Spice level")

    # Adding

    def test_owner_adds_group_with_choices_and_dishes(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.url("option_group_add"), group_post(
            name="  Spice   level ", choices=[("Mild", "0", True), ("Hot", "0.75", True), ("", "", False)],
            items=[self.chicken, self.beef],
        ))
        group = OptionGroup.objects.get()
        self.assertRedirects(r, self.url("option_groups") + f"#group-{group.pk}")
        self.assertEqual(group.restaurant, self.a)
        self.assertEqual(group.name, "Spice level")
        self.assertTrue(group.required)
        self.assertEqual(group.max_choices, 1)
        self.assertEqual([(c.name, c.price, c.sort_order) for c in group.choices.all()],
                         [("Mild", Decimal("0.00"), 1), ("Hot", Decimal("0.75"), 2)])
        self.assertEqual(set(group.items.all()), {self.chicken, self.beef})
        self.assertEqual(set(self.chicken.option_groups.all()), {group})

    def test_new_groups_go_to_the_end(self):
        self.make_group(name="First", sort_order=4)
        self.client.force_login(self.owner)
        self.client.post(self.url("option_group_add"), group_post(name="Second", choices=[("x", "0", True)]))
        self.assertEqual(OptionGroup.objects.get(name="Second").sort_order, 5)

    def test_group_needs_at_least_one_choice(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.url("option_group_add"), group_post(choices=[("", "", True)]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Add at least one choice.")
        self.assertFalse(OptionGroup.objects.exists())

    def test_bad_values_are_refused(self):
        self.client.force_login(self.owner)
        self.make_group(name="Extras")
        cases = [
            (group_post(name="", choices=[("x", "0", True)]), "This field is required."),
            (group_post(name="extras", choices=[("x", "0", True)]), "You already have an option group with this name."),
            (group_post(max_choices=0, choices=[("x", "0", True)]), "Must be at least 1."),
            (group_post(max_choices=21, choices=[("x", "0", True)]), "Can&#x27;t be more than 20."),
            (group_post(choices=[("x", "-1", True)]), "The price can&#x27;t be below zero."),
            (group_post(choices=[("Hot", "0", True), ("hot", "1", True)]), "This choice is already in the group."),
        ]
        for data, message in cases:
            with self.subTest(message=message):
                r = self.client.post(self.url("option_group_add"), data)
                self.assertEqual(r.status_code, 200)
                self.assertContains(r, message)
        self.assertEqual(OptionGroup.objects.count(), 1)

    def test_same_name_allowed_at_another_restaurant(self):
        self.make_group(name="Spice level", restaurant=self.b)
        self.client.force_login(self.owner)
        self.client.post(self.url("option_group_add"), group_post(choices=[("Mild", "0", True)]))
        self.assertEqual(self.a.option_groups.count(), 1)

    def test_cannot_attach_another_restaurants_dish(self):
        self.client.force_login(self.owner)
        r = self.client.post(self.url("option_group_add"), group_post(
            choices=[("Mild", "0", True)], items=[self.other_dish]))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(OptionGroup.objects.exists())
        self.assertFalse(self.other_dish.option_groups.exists())

    def test_blank_price_means_free(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("option_group_add"), group_post(choices=[("Mild", "", True)]))
        self.assertEqual(OptionChoice.objects.get().price, Decimal("0"))

    # Editing

    def test_edit_page_shows_current_values(self):
        group = self.make_group(required=True)
        OptionChoice.objects.create(group=group, name="Mild")
        group.items.add(self.beef)
        self.client.force_login(self.owner)
        r = self.client.get(self.url("option_group_edit", group.pk))
        self.assertContains(r, 'value="Spice level"')
        self.assertContains(r, 'value="Mild"')
        self.assertContains(r, f'value="{self.beef.pk}" checked')
        self.assertNotContains(r, f'value="{self.chicken.pk}" checked')
        self.assertNotContains(r, "Stew")

    def test_owner_edits_renames_deletes_and_adds_choices(self):
        group = self.make_group(required=True)
        mild = OptionChoice.objects.create(group=group, name="Mild", sort_order=1)
        hot = OptionChoice.objects.create(group=group, name="Hot", sort_order=2)
        group.items.add(self.chicken)
        self.client.force_login(self.owner)
        r = self.client.post(self.url("option_group_edit", group.pk), group_post(
            name="Heat", required=False, max_choices=2,
            existing=[(mild, "Mild", "0", True, True), (hot, "Very hot", "1.25", False, False)],
            choices=[("Medium", "0", True)],
            items=[self.beef],
        ))
        self.assertRedirects(r, self.url("option_groups") + f"#group-{group.pk}")
        group.refresh_from_db()
        self.assertEqual((group.name, group.required, group.max_choices), ("Heat", False, 2))
        self.assertFalse(OptionChoice.objects.filter(pk=mild.pk).exists())
        hot.refresh_from_db()
        self.assertEqual((hot.name, hot.price, hot.available), ("Very hot", Decimal("1.25"), False))
        self.assertEqual([c.name for c in group.choices.all()], ["Very hot", "Medium"])
        self.assertEqual(list(group.items.all()), [self.beef])

    def test_cannot_delete_every_choice(self):
        group = self.make_group()
        mild = OptionChoice.objects.create(group=group, name="Mild")
        self.client.force_login(self.owner)
        r = self.client.post(self.url("option_group_edit", group.pk), group_post(
            existing=[(mild, "Mild", "0", True, True)]))
        self.assertContains(r, "Add at least one choice.")
        self.assertTrue(OptionChoice.objects.filter(pk=mild.pk).exists())

    def test_cannot_edit_another_groups_choice_through_the_form(self):
        theirs = self.make_group(name="Theirs", restaurant=self.b)
        their_choice = OptionChoice.objects.create(group=theirs, name="Secret")
        group = self.make_group()
        mine = OptionChoice.objects.create(group=group, name="Mild")
        self.client.force_login(self.owner)
        data = group_post(existing=[(mine, "Mild", "0", True, False)])
        data["choices-0-id"] = str(their_choice.pk)
        data["choices-0-name"] = "Hacked"
        self.client.post(self.url("option_group_edit", group.pk), data)
        their_choice.refresh_from_db()
        self.assertEqual(their_choice.name, "Secret")

    # Deleting and moving

    def test_delete_removes_group_choices_and_dish_links(self):
        group = self.make_group()
        OptionChoice.objects.create(group=group, name="Mild")
        group.items.add(self.chicken)
        self.client.force_login(self.owner)
        r = self.client.post(self.url("option_group_delete", group.pk))
        self.assertRedirects(r, self.url("option_groups"))
        self.assertFalse(OptionGroup.objects.exists())
        self.assertFalse(OptionChoice.objects.exists())
        self.assertFalse(self.chicken.option_groups.exists())
        self.assertTrue(MenuItem.objects.filter(pk=self.chicken.pk).exists())

    def test_delete_needs_post(self):
        group = self.make_group()
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url("option_group_delete", group.pk)).status_code, 405)
        self.assertTrue(OptionGroup.objects.filter(pk=group.pk).exists())

    def test_move_up_and_down(self):
        first = self.make_group(name="First")
        second = self.make_group(name="Second")
        third = self.make_group(name="Third")
        self.client.force_login(self.owner)
        self.client.post(self.url("option_group_move", third.pk), {"direction": "up"})
        self.assertEqual([g.name for g in self.a.option_groups.all()], ["First", "Third", "Second"])
        self.client.post(self.url("option_group_move", first.pk), {"direction": "down"})
        self.assertEqual([g.name for g in self.a.option_groups.all()], ["Third", "First", "Second"])
        # Already at the end: nothing changes.
        self.client.post(self.url("option_group_move", second.pk), {"direction": "down"})
        self.assertEqual([g.name for g in self.a.option_groups.all()], ["Third", "First", "Second"])

    # The dish page

    def dish_post(self, dish, groups):
        return {"name": dish.name, "category": dish.category_id, "price": str(dish.price), "description": "",
                "available": "on", "taxable": "on", "option_groups": [str(g.pk) for g in groups]}

    def test_dish_page_ticks_and_unticks_groups(self):
        spice = self.make_group()
        extras = self.make_group(name="Extras")
        spice.items.add(self.chicken)
        self.client.force_login(self.owner)
        r = self.client.get(self.url("dish_edit", self.chicken.pk))
        self.assertContains(r, "Spice level (Optional, pick 1)")
        self.client.post(self.url("dish_edit", self.chicken.pk), self.dish_post(self.chicken, [extras]))
        self.assertEqual(list(self.chicken.option_groups.all()), [extras])

    def test_new_dish_can_get_groups(self):
        spice = self.make_group()
        self.client.force_login(self.owner)
        data = self.dish_post(self.chicken, [spice])
        data["name"] = "Veggie Momo"
        self.client.post(self.url("dish_add"), data)
        self.assertEqual(list(MenuItem.objects.get(name="Veggie Momo").option_groups.all()), [spice])

    def test_dish_page_refuses_another_restaurants_group(self):
        theirs = self.make_group(restaurant=self.b)
        self.client.force_login(self.owner)
        r = self.client.post(self.url("dish_edit", self.chicken.pk), self.dish_post(self.chicken, [theirs]))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(self.chicken.option_groups.exists())

    def test_dish_page_without_groups_points_to_options_page(self):
        self.client.force_login(self.owner)
        r = self.client.get(self.url("dish_edit", self.chicken.pk))
        self.assertContains(r, "No option groups yet")
        self.assertContains(r, self.url("option_groups"))

    # Arabic

    def test_arabic_boxes_only_when_arabic_is_on(self):
        group = self.make_group(name_ar="درجة الحرارة")
        OptionChoice.objects.create(group=group, name="Mild", name_ar="خفيف")
        self.client.force_login(self.owner)
        r = self.client.get(self.url("option_group_edit", group.pk))
        self.assertNotContains(r, "name_ar")
        # Saving with Arabic off keeps the Arabic text.
        choice = group.choices.get()
        self.client.post(self.url("option_group_edit", group.pk), group_post(
            existing=[(choice, "Mild", "0", True, False)]))
        group.refresh_from_db()
        choice.refresh_from_db()
        self.assertEqual((group.name_ar, choice.name_ar), ("درجة الحرارة", "خفيف"))

        self.a.arabic_enabled = True
        self.a.save()
        r = self.client.get(self.url("option_group_edit", group.pk))
        self.assertContains(r, 'name="name_ar"')
        self.assertContains(r, 'name="choices-0-name_ar"')
        data = group_post(existing=[(choice, "Mild", "0", True, False)], name_ar="الحرارة")
        data["choices-0-name_ar"] = "عادي"
        self.client.post(self.url("option_group_edit", group.pk), data)
        group.refresh_from_db()
        choice.refresh_from_db()
        self.assertEqual((group.name_ar, choice.name_ar), ("الحرارة", "عادي"))


class OptionModelTests(TestCase):
    def test_labels(self):
        r = Restaurant.objects.create(name="A", subdomain="a")
        group = OptionGroup.objects.create(restaurant=r, name="Extras", max_choices=3)
        self.assertEqual(group.rule_label, "Optional, up to 3")
        self.assertFalse(group.single)
        group.required, group.max_choices = True, 1
        self.assertEqual(group.rule_label, "Required, pick 1")
        self.assertTrue(group.single)
        self.assertEqual(OptionChoice(group=group, name="Egg", price=Decimal("1.5")).price_display, "+$1.50")
        self.assertEqual(OptionChoice(group=group, name="Mild").price_display, "")


from datetime import time  # noqa: E402

from .dish_options import make_key, parse_key  # noqa: E402
from .models import Order, OrderItemOption  # noqa: E402


class CartKeyTests(TestCase):
    def test_keys(self):
        self.assertEqual(make_key(12), "12")
        self.assertEqual(make_key(12, [14, 5, 9, 5]), "12:5.9.14")
        self.assertEqual(parse_key("12"), (12, []))
        self.assertEqual(parse_key("12:5.9.14"), (12, [5, 9, 14]))
        for bad in ("x", "12:a", "12:5.5", ""):
            with self.subTest(bad=bad):
                self.assertIsNone(parse_key(bad))


class CustomerOptionsTests(TestCase):
    """Customers pick choices, the cart and order keep them, the kitchen sees them."""

    def setUp(self):
        # Checkouts count toward the per-address order limit, kept in the cache. Start and end
        # clean, so these orders don't use up the limit for other tests.
        cache.clear()
        self.addCleanup(cache.clear)
        # Open 24 hours, so "as soon as possible" works whatever time the tests run.
        self.r = Restaurant.objects.create(name="MoMo", subdomain="momo", opens_at=time(0, 0), closes_at=time(0, 0),
                                           tax_rate=Decimal("10"))
        self.other = Restaurant.objects.create(name="B", subdomain="b", opens_at=time(0, 0), closes_at=time(0, 0))
        cat = MenuCategory.objects.create(restaurant=self.r, name="Momo")
        self.momo = MenuItem.objects.create(category=cat, name="Chicken Momo", price="10.00")
        self.lassi = MenuItem.objects.create(category=cat, name="Mango Lassi", price="4.00")
        self.spice = OptionGroup.objects.create(restaurant=self.r, name="Spice level", name_ar="الحرارة",
                                                required=True, max_choices=1, sort_order=1)
        self.mild = OptionChoice.objects.create(group=self.spice, name="Mild", name_ar="خفيف", sort_order=1)
        self.hot = OptionChoice.objects.create(group=self.spice, name="Hot", name_ar="حار", sort_order=2)
        self.extras = OptionGroup.objects.create(restaurant=self.r, name="Extras", max_choices=2, sort_order=2)
        self.chutney = OptionChoice.objects.create(group=self.extras, name="Chutney", price="0.75", sort_order=1)
        self.egg = OptionChoice.objects.create(group=self.extras, name="Egg", price="1.50", sort_order=2)
        self.cheese = OptionChoice.objects.create(group=self.extras, name="Cheese", price="1.00", sort_order=3)
        self.spice.items.add(self.momo)
        self.extras.items.add(self.momo)
        other_group = OptionGroup.objects.create(restaurant=self.other, name="Theirs")
        self.their_choice = OptionChoice.objects.create(group=other_group, name="Secret")

    def url(self, name, sub="momo"):
        return reverse(name, kwargs={"subdomain": sub})

    def add(self, item, choices=(), quantity=1):
        data = {"item_id": item.pk, "quantity": quantity, "choice": [c.pk for c in choices]}
        return self.client.post(self.url("cart_add_with_options"), data)

    def cart(self):
        return self.client.session["cart"]["momo"]

    def checkout(self):
        return self.client.post(self.url("checkout"), {"customer_name": "Sam", "phone_number": "3135550100"})

    # The menu

    def test_menu_sends_the_questions_and_marks_the_dish(self):
        r = self.client.get(self.url("menu"))
        self.assertContains(r, 'data-options="1"')
        self.assertContains(r, 'id="dish-options"')
        self.assertContains(r, "Spice level")
        self.assertContains(r, "Choices available")
        self.assertNotContains(r, "Secret")

    def test_menu_without_options_has_no_panel(self):
        OptionGroup.objects.filter(restaurant=self.r).delete()
        r = self.client.get(self.url("menu"))
        self.assertNotContains(r, 'id="dish-options"')
        self.assertNotContains(r, 'data-options="1"')

    def test_menu_in_arabic_uses_arabic_choice_names(self):
        self.r.arabic_enabled = True
        self.r.save()
        r = self.client.get("/ar" + self.url("menu"))
        self.assertContains(r, "\\u0627\\u0644\\u062d\\u0631\\u0627\\u0631\\u0629")  # الحرارة, escaped in the JSON

    def test_required_group_all_sold_out_makes_dish_unorderable(self):
        OptionChoice.objects.filter(group=self.spice).update(available=False)
        r = self.client.get(self.url("menu"))
        self.assertContains(r, '<div class="soldout">Sold out</div>', html=True)
        self.assertEqual(self.add(self.momo, [self.mild]).status_code, 400)

    # Adding

    def test_add_with_choices_makes_a_line_with_the_right_price(self):
        r = self.add(self.momo, [self.hot, self.egg, self.chutney], quantity=2)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["item_quantity"], 2)
        self.assertEqual(data["total"], "24.50")  # (10 + 1.50 + 0.75) x 2
        key = make_key(self.momo.pk, [self.hot.pk, self.egg.pk, self.chutney.pk])
        self.assertEqual(self.cart(), {key: 2})

    def test_same_choices_add_up_and_different_choices_make_new_lines(self):
        self.add(self.momo, [self.hot])
        self.add(self.momo, [self.hot])
        self.add(self.momo, [self.mild])
        r = self.add(self.momo, [self.mild, self.cheese])
        self.assertEqual(len(self.cart()), 3)
        self.assertEqual(r.json()["item_quantity"], 4)
        self.assertEqual(self.cart()[make_key(self.momo.pk, [self.hot.pk])], 2)

    def test_server_refuses_bad_choices(self):
        cases = [
            ([], "Please choose: Spice level."),
            ([self.mild, self.hot], "Spice level: choose up to 1."),
            ([self.mild, self.egg, self.chutney, self.cheese], "Extras: choose up to 2."),
            ([self.mild, self.their_choice], "One of your choices is no longer available."),
        ]
        for choices, message in cases:
            with self.subTest(message=message):
                r = self.add(self.momo, choices)
                self.assertEqual(r.status_code, 400)
                self.assertIn(message, " ".join(r.json()["errors"]))
        self.assertEqual(self.client.session.get("cart", {}).get("momo", {}), {})

    def test_sold_out_choice_is_refused(self):
        self.egg.available = False
        self.egg.save()
        r = self.add(self.momo, [self.mild, self.egg])
        self.assertEqual(r.status_code, 400)
        self.assertIn("Egg is sold out", r.json()["errors"][0])

    def test_choice_for_a_dish_without_options_is_refused(self):
        r = self.add(self.lassi, [self.egg])
        self.assertEqual(r.status_code, 400)

    def test_plain_dish_still_uses_the_old_way(self):
        r = self.client.post(self.url("cart_set"), {"item_id": self.lassi.pk, "quantity": 3})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.cart(), {str(self.lassi.pk): 3})

    def test_dish_with_options_cannot_skip_the_panel(self):
        r = self.client.post(self.url("cart_set"), {"item_id": self.momo.pk, "quantity": 1})
        self.assertEqual(r.status_code, 400)
        self.client.post(self.url("add_to_cart"), {"item_id": self.momo.pk, "quantity": 1})
        self.assertEqual(self.client.session.get("cart", {}).get("momo", {}), {})

    def test_cannot_add_another_restaurants_dish(self):
        their = MenuItem.objects.create(category=MenuCategory.objects.create(restaurant=self.other, name="M"),
                                        name="Stew", price="5")
        self.assertEqual(self.add(their).status_code, 404)

    # The cart

    def test_cart_page_shows_choices_and_unit_price(self):
        self.add(self.momo, [self.hot, self.egg])
        r = self.client.get(self.url("cart"))
        self.assertContains(r, "Hot, Egg (+$1.50)")
        self.assertContains(r, "$11.50 each")
        key = make_key(self.momo.pk, [self.hot.pk, self.egg.pk])
        self.assertContains(r, f'name="key" value="{key}"')

    def test_cart_buttons_change_one_line_only(self):
        self.add(self.momo, [self.hot])
        self.add(self.momo, [self.mild])
        hot_key = make_key(self.momo.pk, [self.hot.pk])
        mild_key = make_key(self.momo.pk, [self.mild.pk])
        self.client.post(self.url("update_cart"), {"key": hot_key, "quantity": 3})
        self.client.post(self.url("update_cart"), {"key": mild_key, "quantity": 0})
        self.assertEqual(self.cart(), {hot_key: 3})

    def test_old_cart_buttons_with_item_id_still_work(self):
        self.client.post(self.url("cart_set"), {"item_id": self.lassi.pk, "quantity": 1})
        self.client.post(self.url("update_cart"), {"item_id": self.lassi.pk, "quantity": 4})
        self.assertEqual(self.cart(), {str(self.lassi.pk): 4})

    def test_line_drops_when_choice_sells_out_or_dish_gets_a_new_required_question(self):
        self.client.post(self.url("cart_set"), {"item_id": self.lassi.pk, "quantity": 1})
        self.add(self.momo, [self.hot, self.egg])
        self.egg.available = False
        self.egg.save()
        r = self.client.get(self.url("cart"))
        self.assertNotContains(r, "Chicken Momo")
        self.assertContains(r, "Mango Lassi")
        # A plain dish that is then given a required question can't be ordered without answering it.
        self.spice.items.add(self.lassi)
        r = self.client.get(self.url("cart"))
        self.assertContains(r, "Your cart is empty.")

    def test_price_change_after_adding_uses_the_new_price(self):
        self.add(self.momo, [self.hot, self.egg])
        self.egg.price = Decimal("2.00")
        self.egg.save()
        r = self.client.get(self.url("cart"))
        self.assertContains(r, "$12.00 each")

    # Checkout and the order

    def test_checkout_saves_choices_as_they_were(self):
        self.add(self.momo, [self.egg, self.hot], quantity=2)
        self.client.post(self.url("cart_set"), {"item_id": self.lassi.pk, "quantity": 1})
        self.checkout()
        order = Order.objects.get()
        momo_line = order.items.get(menu_item=self.momo)
        self.assertEqual(momo_line.unit_price, Decimal("11.50"))
        self.assertEqual(momo_line.line_total, Decimal("23.00"))
        self.assertEqual([(o.group_name, o.name, o.price) for o in momo_line.options.all()],
                         [("Spice level", "Hot", Decimal("0.00")), ("Extras", "Egg", Decimal("1.50"))])
        self.assertEqual(momo_line.options_text, "Hot, Egg")
        self.assertFalse(order.items.get(menu_item=self.lassi).options.exists())
        self.assertEqual(order.subtotal, Decimal("27.00"))
        self.assertEqual(order.tax_amount, Decimal("2.70"))
        self.assertEqual(order.total_price, Decimal("29.70"))
        # Editing or deleting the menu later doesn't change the order.
        self.spice.delete()
        self.egg.name = "Duck egg"
        self.egg.save()
        self.assertEqual(momo_line.options.count(), 2)
        self.assertEqual(OrderItemOption.objects.filter(name="Egg").count(), 1)

    def test_extras_are_not_taxed_on_an_untaxed_dish(self):
        self.momo.taxable = False
        self.momo.save()
        self.add(self.momo, [self.hot, self.egg])
        self.checkout()
        order = Order.objects.get()
        self.assertEqual(order.subtotal, Decimal("11.50"))
        self.assertEqual(order.tax_amount, Decimal("0.00"))

    def test_order_status_page_and_kitchen_card_show_choices(self):
        self.add(self.momo, [self.hot, self.egg])
        r = self.client.post(self.url("checkout"), {"customer_name": "Sam", "phone_number": "3135550100"}, follow=True)
        self.assertContains(r, "Hot, Egg")
        User = get_user_model()
        kitchen = User.objects.create_user("k", password="pw12345!")
        StaffProfile.objects.create(user=kitchen, restaurant=self.r)
        self.client.force_login(kitchen)
        r = self.client.get(self.url("restaurant_orders"))
        self.assertContains(r, "Spice level: <strong>Hot</strong>", html=False)
        self.assertContains(r, '<bdi>Extras: <strong>Egg</strong></bdi> (<bdi dir="ltr">+$1.50</bdi>)', html=False)
        Order.objects.update(status="collected")  # history lists finished orders
        r = self.client.get(self.url("order_history"))
        self.assertContains(r, "Spice level: <strong>Hot</strong>", html=False)

    def test_arabic_order_status_shows_arabic_choice_names(self):
        self.r.arabic_enabled = True
        self.r.save()
        self.add(self.momo, [self.hot])
        r = self.client.post("/ar" + self.url("checkout"), {"customer_name": "Sam", "phone_number": "3135550100"},
                             follow=True)
        self.assertContains(r, "حار")

    def test_past_orders_show_choices(self):
        self.add(self.momo, [self.hot])
        self.checkout()
        Order.objects.update(status="collected")
        r = self.client.get(self.url("past_orders"))
        self.assertContains(r, '<small class="choices">Hot</small>', html=True)

    # The kitchen's sold out switch for one choice

    def test_kitchen_marks_a_choice_sold_out(self):
        User = get_user_model()
        kitchen = User.objects.create_user("k", password="pw12345!")
        StaffProfile.objects.create(user=kitchen, restaurant=self.r)
        self.client.force_login(kitchen)
        r = self.client.get(self.url("menu_availability"))
        self.assertContains(r, "Option: Extras")
        self.assertContains(r, f'data-choice="{self.egg.pk}"')
        r = self.client.post(self.url("set_choice_availability"), {"choice_id": self.egg.pk, "available": "0"})
        self.assertEqual(r.json(), {"available": False})
        self.egg.refresh_from_db()
        self.assertFalse(self.egg.available)
        # Not another restaurant's choice.
        r = self.client.post(self.url("set_choice_availability"), {"choice_id": self.their_choice.pk, "available": "0"})
        self.assertEqual(r.status_code, 404)

    def test_choice_switch_needs_staff(self):
        r = self.client.post(self.url("set_choice_availability"), {"choice_id": self.egg.pk, "available": "0"})
        self.assertEqual(r.status_code, 302)
        self.egg.refresh_from_db()
        self.assertTrue(self.egg.available)


from io import BytesIO  # noqa: E402

from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402

from . import menu_import  # noqa: E402
from .models import MenuImport  # noqa: E402


def xlsx_file(menu_rows, option_rows=None, sheet_name="Options"):
    from openpyxl import Workbook
    book = Workbook()
    book.active.title = "Menu"
    for row in menu_rows:
        book.active.append(row)
    if option_rows is not None:
        sheet = book.create_sheet(sheet_name)
        for row in option_rows:
            sheet.append(row)
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


MENU = [
    ["category", "name", "price", "options"],
    ["Momo", "Chicken Momo", "11.99", "Spice level, Extras"],
    ["", "Beef Momo", "12.99", "Spice level"],
    ["Drinks", "Mango Lassi", "4.50", ""],
]
OPTIONS = [
    ["group", "rule", "up to", "choice", "price", "group (arabic)", "choice (arabic)"],
    ["Spice level", "required", 1, "Mild", 0, "الحرارة", "خفيف"],
    ["", "", "", "Hot", "", "", "حار"],
    ["Extras", "optional", 2, "Cheese", 1, "", ""],
    ["", "", "", "Egg", "$1.50", "", ""],
]


class ImportOptionsParsingTests(TestCase):
    def test_reads_options_column_and_sheet(self):
        rows, option_rows = menu_import.read_file(xlsx_file(MENU, OPTIONS), "menu.xlsx")
        self.assertEqual([r["options"] for r in rows], ["Spice level, Extras", "Spice level", ""])
        self.assertEqual(len(option_rows), 4)
        self.assertEqual(option_rows[1]["group"], "Spice level")  # blank group continues the one above
        self.assertEqual(option_rows[1]["rule"], "required")
        groups = menu_import.option_groups_from_rows(option_rows)
        self.assertEqual([(g["name"], g["required"], g["max"]) for g in groups],
                         [("Spice level", True, 1), ("Extras", False, 2)])
        self.assertEqual([c["price"] for c in groups[1]["choices"]], [Decimal("1.00"), Decimal("1.50")])
        self.assertEqual(groups[0]["name_ar"], "الحرارة")
        self.assertFalse(any(g["errors"] for g in groups))

    def test_no_options_sheet_and_csv(self):
        rows, option_rows = menu_import.read_file(xlsx_file(MENU), "menu.xlsx")
        self.assertEqual(option_rows, [])
        csv_data = "category,name,price,options\nMomo,Chicken Momo,11.99,Spice level\n".encode()
        rows, option_rows = menu_import.read_file(csv_data, "menu.csv")
        self.assertEqual(rows[0]["options"], "Spice level")
        self.assertEqual(option_rows, [])

    def test_arabic_sheet_name_works(self):
        _rows, option_rows = menu_import.read_file(xlsx_file(MENU, OPTIONS, sheet_name="الخيارات"), "menu.xlsx")
        self.assertEqual(len(option_rows), 4)

    def test_blank_up_to_defaults(self):
        groups = menu_import.option_groups_from_rows([
            {"group": "Sauce", "rule": "required", "max": "", "choice": "Red", "price": ""},
            {"group": "Extras", "rule": "", "max": "", "choice": "A", "price": ""},
            {"group": "Extras", "rule": "", "max": "", "choice": "B", "price": ""},
            {"group": "Extras", "rule": "", "max": "", "choice": "C", "price": ""},
        ])
        self.assertEqual([(g["required"], g["max"]) for g in groups], [(True, 1), (False, 3)])

    def test_option_sheet_errors(self):
        groups = menu_import.option_groups_from_rows([
            {"group": "Sauce", "rule": "maybe", "max": "40", "choice": "Red", "price": "abc"},
            {"group": "Sauce", "rule": "maybe", "max": "40", "choice": "red", "price": ""},
            {"group": "Sauce", "rule": "maybe", "max": "40", "choice": "", "price": ""},
        ])
        text = " ".join(groups[0]["errors"])
        self.assertIn('Rule "maybe" should be', text)
        self.assertIn('"Up to" should be a whole number', text)
        self.assertIn("isn't a valid amount", text)
        self.assertIn("listed twice", text)
        self.assertIn("Choice name is missing", text)

    def test_options_sheet_needs_titles(self):
        with self.assertRaises(menu_import.ImportFileError):
            menu_import.read_file(xlsx_file(MENU, [["foo", "bar"], ["a", "b"]]), "menu.xlsx")

    def test_group_names_split(self):
        self.assertEqual(menu_import.split_group_names(" Spice level ,Extras;  extras، صوص"),
                         ["Spice level", "Extras", "صوص"])

    def test_unknown_group_is_an_error_only_when_checked(self):
        rows = [{"category": "M", "name": "A", "description": "", "price": "1", "available": True, "options": "Nope"}]
        self.assertEqual(menu_import.validate_rows(rows)[0]["errors"], [])
        self.assertIn('Unknown option group "Nope"', menu_import.validate_rows(rows, set())[0]["errors"][0])


class ImportOptionsFlowTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.r = Restaurant.objects.create(name="A", subdomain="a")
        self.owner = User.objects.create_user("owner", password="pw12345!")
        StaffProfile.objects.create(user=self.owner, restaurant=self.r, role="owner")
        self.client.force_login(self.owner)

    def url(self, name, **kw):
        return reverse(name, kwargs={"subdomain": "a", **kw})

    def upload(self, data, name="menu.xlsx"):
        r = self.client.post(self.url("import_upload"), {"file": SimpleUploadedFile(name, data)})
        draft = MenuImport.objects.latest("pk")
        self.assertRedirects(r, self.url("import_review", pk=draft.pk))
        return draft

    def post_review(self, draft, action="confirm"):
        data = {"count": len(draft.rows), "action": action}
        for i, row in enumerate(draft.rows):
            for field in ("category", "name", "description", "price", "options"):
                data[f"{field}_{i}"] = row.get(field, "")
            data[f"available_{i}"] = "on"
        return self.client.post(self.url("import_review", pk=draft.pk), data)

    def test_full_import_creates_groups_choices_and_links(self):
        draft = self.upload(xlsx_file(MENU, OPTIONS))
        r = self.client.get(self.url("import_review", pk=draft.pk))
        self.assertContains(r, "Options sheet: 2 groups")
        self.assertContains(r, "Required, pick 1")
        self.assertContains(r, 'value="Spice level, Extras"')
        r = self.post_review(draft)
        self.assertRedirects(r, self.url("import_upload"))
        spice = OptionGroup.objects.get(name="Spice level")
        self.assertEqual((spice.required, spice.max_choices), (True, 1))
        self.assertEqual([c.name for c in spice.choices.all()], ["Mild", "Hot"])
        self.assertEqual(spice.name_ar, "")  # Arabic is off for this restaurant
        extras = OptionGroup.objects.get(name="Extras")
        self.assertEqual([(c.name, c.price) for c in extras.choices.all()],
                         [("Cheese", Decimal("1.00")), ("Egg", Decimal("1.50"))])
        chicken = MenuItem.objects.get(name="Chicken Momo")
        self.assertEqual({g.name for g in chicken.option_groups.all()}, {"Spice level", "Extras"})
        self.assertEqual([g.name for g in MenuItem.objects.get(name="Beef Momo").option_groups.all()], ["Spice level"])
        self.assertFalse(MenuItem.objects.get(name="Mango Lassi").option_groups.exists())
        self.assertIn("option groups: 2 added, 0 updated", MenuImport.objects.get(pk=draft.pk).summary)

    def test_second_import_updates_and_never_deletes(self):
        self.post_review(self.upload(xlsx_file(MENU, OPTIONS)))
        spice = OptionGroup.objects.get(name="Spice level")
        OptionChoice.objects.create(group=spice, name="Medium")  # added by hand, not in the file
        options = [OPTIONS[0], ["spice level", "optional", 1, "Hot", "0.25", "", ""]]
        menu = [MENU[0], ["Momo", "Chicken Momo", "11.99", "Spice level"], ["Momo", "Beef Momo", "12.99", ""]]
        self.post_review(self.upload(xlsx_file(menu, options)))
        spice.refresh_from_db()
        self.assertFalse(spice.required)
        self.assertEqual(OptionGroup.objects.filter(name__iexact="spice level").count(), 1)
        self.assertEqual({(c.name, c.price) for c in spice.choices.all()},
                         {("Mild", Decimal("0.00")), ("Hot", Decimal("0.25")), ("Medium", Decimal("0.00"))})
        self.assertTrue(OptionGroup.objects.filter(name="Extras").exists())
        # A filled cell sets exactly these groups; a blank cell keeps what the dish had.
        self.assertEqual([g.name for g in MenuItem.objects.get(name="Chicken Momo").option_groups.all()], ["Spice level"])
        self.assertEqual([g.name for g in MenuItem.objects.get(name="Beef Momo").option_groups.all()], ["Spice level"])

    def test_csv_can_name_existing_groups(self):
        group = OptionGroup.objects.create(restaurant=self.r, name="Sauce")
        OptionChoice.objects.create(group=group, name="Red")
        draft = self.upload("category,name,price,options\nMomo,Chicken Momo,11.99,sauce\n".encode(), "menu.csv")
        self.post_review(draft)
        self.assertEqual(list(MenuItem.objects.get(name="Chicken Momo").option_groups.all()), [group])

    def test_unknown_group_blocks_confirm(self):
        draft = self.upload("category,name,price,options\nMomo,Chicken Momo,11.99,Nope\n".encode(), "menu.csv")
        r = self.post_review(draft)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Unknown option group")
        self.assertFalse(MenuItem.objects.exists())

    def test_bad_options_sheet_blocks_confirm(self):
        bad = [OPTIONS[0], ["Spice level", "sometimes", 1, "Mild", 0, "", ""]]
        draft = self.upload(xlsx_file(MENU[:2] + [["", "Beef Momo", "12.99", ""]], bad))
        r = self.post_review(draft)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "The Options sheet has 1 problem")
        self.assertFalse(MenuItem.objects.exists())
        self.assertFalse(OptionGroup.objects.exists())

    def test_arabic_names_saved_when_arabic_is_on(self):
        self.r.arabic_enabled = True
        self.r.save()
        self.post_review(self.upload(xlsx_file(MENU, OPTIONS)))
        spice = OptionGroup.objects.get(name="Spice level")
        self.assertEqual(spice.name_ar, "الحرارة")
        self.assertEqual([c.name_ar for c in spice.choices.all()], ["خفيف", "حار"])

    def test_other_restaurants_groups_are_not_used(self):
        other = Restaurant.objects.create(name="B", subdomain="b")
        OptionGroup.objects.create(restaurant=other, name="Sauce")
        draft = self.upload("category,name,price,options\nMomo,Chicken Momo,11.99,Sauce\n".encode(), "menu.csv")
        r = self.post_review(draft)
        self.assertContains(r, "Unknown option group")

    def test_excel_template_has_both_sheets(self):
        from openpyxl import load_workbook
        r = self.client.get(self.url("import_template_xlsx"))
        self.assertEqual(r.status_code, 200)
        book = load_workbook(BytesIO(r.content))
        self.assertEqual(book.sheetnames, ["Menu", "Options"])
        # The template itself imports cleanly.
        rows, option_rows = menu_import.read_file(r.content, "menu-template.xlsx")
        groups = menu_import.option_groups_from_rows(option_rows)
        self.assertFalse(any(g["errors"] for g in groups))
        known = {g["name"].lower() for g in groups}
        self.assertFalse(any(res["errors"] for res in menu_import.validate_rows(rows, known)))

    def test_kitchen_staff_cannot_get_template(self):
        User = get_user_model()
        k = User.objects.create_user("k", password="pw12345!")
        StaffProfile.objects.create(user=k, restaurant=self.r)
        self.client.force_login(k)
        self.assertEqual(self.client.get(self.url("import_template_xlsx")).status_code, 403)
