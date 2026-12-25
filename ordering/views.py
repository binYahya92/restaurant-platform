from decimal import Decimal, ROUND_HALF_UP

import csv
from io import BytesIO


from django.contrib.auth import get_user_model, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django import forms
from django.contrib import messages
from django.http import Http404, HttpResponse, JsonResponse

from django.shortcuts import render, get_object_or_404, redirect
from django.views.decorators.http import require_http_methods

from .forms import (
    CategoryForm, CheckoutForm, ClosedDateForm, DayHoursForm, RestaurantSettingsForm, DishForm, FindOrderForm,
    OptionChoiceFormSet, OptionGroupForm, StaffAddForm, StaffPasswordForm,
)
from . import dish_options, menu_import, pickup_slots
from .client_ip import client_ip  # the visitor's real address, also behind Railway's proxy
from .language import customer_language
from .models import Restaurant, ClosedDate, DayHours, MenuCategory, MenuItem, OptionChoice, OptionGroup, OrderItemOption, StaffProfile, Order, OrderEvent, OrderItem, MenuImport, SCHEDULE_WINDOW_MINUTES, ALERT_ESCALATE_MINUTES
from . import staff_sessions
from . import staff_language as staff_lang
from django.utils.http import url_has_allowed_host_and_scheme

from datetime import date, datetime, time, timedelta
from django.utils.formats import date_format
from django.core.cache import cache
from django.utils import timezone, translation
from django.views.decorators.cache import never_cache
from functools import wraps
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.db.models.functions import Coalesce


def parse_quantity(value, default):
    try:
        quantity = int(value)
    except (TypeError, ValueError):
        return default
    return min(quantity, 99)

def add_tax(restaurant, subtotal, taxable_subtotal=None):
    """Tax is charged only on taxable dishes (taxable_subtotal); the total is the full subtotal plus that tax."""
    if taxable_subtotal is None:
        taxable_subtotal = subtotal
    tax = (taxable_subtotal * restaurant.tax_rate / Decimal("100")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return tax, subtotal + tax


def cart_tax(restaurant, items, subtotal):
    taxable = sum((line["line_total"] for line in items if line["item"].taxable), Decimal("0.00"))
    return add_tax(restaurant, subtotal, taxable)

ORDER_TOKEN_SALT = "order-status"

# gettext_lazy waits until the text is shown, then translates it into
# the language of that page. Plain gettext would translate once, at server start.
STATUS_MESSAGES = {
    "pending": (gettext_lazy("Order received"), gettext_lazy("Waiting for the restaurant to accept your order.")),
    "confirmed": (gettext_lazy("Accepted"), gettext_lazy("The restaurant is preparing your order.")),
    "ready": (gettext_lazy("Ready for pickup!"), gettext_lazy("Pay at the counter when you collect it.")),
    "collected": (gettext_lazy("Collected"), gettext_lazy("Thanks! Enjoy your meal.")),
    "cancelled": (gettext_lazy("Sorry, the restaurant couldn't accept this order"), gettext_lazy("You have not been charged.")),
    "no_show": (gettext_lazy("Order not collected"), gettext_lazy("This order was not picked up, so the restaurant closed it. Please call them if this is a mistake.")),
}

FINISHED_STATUSES = ("collected", "cancelled", "no_show")
CANCEL_NOTICE_MINUTES = 10

# Wait times the kitchen can pick when accepting an "as soon as possible" order.
# The quick ones are big buttons; the longer ones sit in a "More" drop-down.
WAIT_MINUTES_QUICK = [15, 30, 45, 60]
WAIT_MINUTES_MORE = [75, 90, 120, 150, 180]
ALLOWED_WAIT_MINUTES = set(WAIT_MINUTES_QUICK + WAIT_MINUTES_MORE)


def wait_label(minutes):
    """15 -> "15 min", 60 -> "1 hour", 90 -> "1 h 30 min", 120 -> "2 hours" (in the page's language)."""
    hours, mins = divmod(minutes, 60)
    if not hours:
        return _("%(n)s min") % {"n": mins}
    if not mins:
        return ngettext("%(n)s hour", "%(n)s hours", hours) % {"n": hours}
    return _("%(h)s h %(m)s min") % {"h": hours, "m": mins}


def wait_choices(minutes_list):
    """[(15, "15 min"), ...] worked out on each page, so the labels follow the staff member's language."""
    return [(m, wait_label(m)) for m in minutes_list]


def promised_ready_time(now, wait_minutes):
    """now + wait, rounded UP to the next 5 minutes, so the customer sees 6:45 PM rather than 6:43 PM."""
    target = now + timedelta(minutes=wait_minutes)
    on_mark = target.replace(second=0, microsecond=0) - timedelta(minutes=target.minute % 5)
    return on_mark if on_mark == target else on_mark + timedelta(minutes=5)


DELAY_STEP_MINUTES = 10
MAX_WAIT_MINUTES = 180  # a promise can never be pushed further than 3 hours from now


def clock(value):
    """A datetime as a local clock time like "6:45 PM"."""
    return date_format(timezone.localtime(value), "g:i A")

def staff_when(value):
    """A pickup time for staff pages, like "Tue, Dec 8 at 7:00 PM" (in the staff member's language)."""
    return _("%(date)s at %(time)s") % {"date": date_format(timezone.localtime(value), "D, M j"), "time": clock(value)}


def make_order_token(order):
    return signing.dumps(order.pk, salt=ORDER_TOKEN_SALT)


def order_from_token(restaurant, token):
    try:
        order_id = signing.loads(token, salt=ORDER_TOKEN_SALT, max_age=60 * 60 * 24 * 2)
    except signing.BadSignature:
        raise Http404
    return get_object_or_404(Order, pk=order_id, restaurant=restaurant)


def pickup_note(order):
    """ "Tuesday, December 8 at 7:00 PM" for a scheduled order, else empty.

    Sent with every status poll, so if staff change the time the customer's page updates by itself.
    """
    if not order.pickup_time:
        return ""
    return _("%(date)s at %(time)s") % {
        "date": date_format(timezone.localtime(order.pickup_time), "l, F j"),
        "time": clock(order.pickup_time),
    }


def order_status_payload(order):
    title, message = STATUS_MESSAGES.get(order.status, (order.get_status_display(), ""))
    reason = order.rejection_reason
    if order.cancelled_by_customer:
        title = _("Order cancelled")
        message = _("You cancelled this order. You have not been charged.")
        reason = ""
    ready_note = ""
    if order.status == "confirmed" and order.ready_at:
        if order.is_running_late:
            ready_note = _("Running a little late. It should be ready very soon.")
        else:
            ready_note = _("Ready at about %(time)s") % {"time": clock(order.ready_at)}
    return {
        "status": order.status,
        "title": str(title),
        "message": str(message),
        "reason": reason,
        # The cancel box "until the restaurant accepts". While a new pickup time waits for an
        # answer, the confirm box has its own Cancel button instead.
        "can_cancel": order.status == "pending" and not order.waiting_for_time_confirm,
        "confirm_time": order.waiting_for_time_confirm,
        "ready_note": ready_note,
        "pickup_note": pickup_note(order),
    }


def orders_context(restaurant):
    orders = Order.objects.filter(restaurant=restaurant).prefetch_related("items__menu_item", "items__options", "events")
    now = timezone.now()
    due_by = now + timedelta(minutes=SCHEDULE_WINDOW_MINUTES)
    start_of_today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    recently = now - timedelta(minutes=CANCEL_NOTICE_MINUTES)

    just_cancelled = list(
        orders.filter(
            status="cancelled",
            rejection_reason=Order.CANCELLED_BY_CUSTOMER,
            updated_at__gte=recently,
            cancel_noted_at__isnull=True,  # staff tapped "Noted": it goes straight to Finished
        ).order_by("-updated_at")
    )

    # An order is "due now" if it has no pickup time (as soon as possible)
    # or its pickup time is within the next hour (or already passed).
    due_now = Q(pickup_time__isnull=True) | Q(pickup_time__lte=due_by)
    soonest = Coalesce("pickup_time", "created_at")

    # The Open / Paused / Closed switch, sent with every refresh so a Closed that ended
    # by itself overnight shows Open on a screen that was left on.
    switch = pickup_slots.switch_status(restaurant, now)
    # Every order still waiting for Accept or Reject: the New list plus new scheduled orders
    # further ahead. The screen keeps ringing while this list is not empty.
    waiting = list(orders.filter(status="pending").order_by(soonest))
    return {
        "waiting": waiting,
        "urgent_ids": [o.pk for o in waiting if o.waiting_too_long],
        "escalate_minutes": ALERT_ESCALATE_MINUTES,
        "switch_status": switch,
        "switch_note": switch_note(restaurant, switch),
        "restaurant": restaurant,
        "wait_quick": wait_choices(WAIT_MINUTES_QUICK),
        "wait_more": wait_choices(WAIT_MINUTES_MORE),
        "just_cancelled": just_cancelled,
        "future": orders.filter(status__in=["pending", "confirmed"], pickup_time__gt=due_by).order_by("pickup_time"),
        "pending": orders.filter(due_now, status="pending").order_by(soonest),
        # Accepted orders: the one due first is on top. That is the pickup time for scheduled
        # orders and the promised ready time for as-soon-as-possible ones.
        "confirmed": orders.filter(due_now, status="confirmed")
        .order_by(Coalesce("pickup_time", "ready_at", "created_at"), "created_at"),
        "ready": orders.filter(status="ready").order_by("created_at"),
        "done": orders.filter(status__in=FINISHED_STATUSES, updated_at__gte=start_of_today)
        .exclude(pk__in=[o.pk for o in just_cancelled])
        .order_by("-updated_at"),
    }

def digits_tail(value):
    digits = "".join(c for c in (value or "") if c.isdigit())
    return digits[-10:]


def record_event(order, action, user=None, detail=""):
    """Add a line to the order's history. No user means the customer did it."""
    if user is not None and user.is_authenticated:
        who = user.get_full_name() or user.get_username()
    else:
        user, who = None, "Customer"
    OrderEvent.objects.create(order=order, user=user, who=who, action=action, detail=detail[:200])


def user_can_manage(user, restaurant):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, "staff_profile", None)
    return profile is not None and profile.restaurant_id == restaurant.pk


def staff_required(view):
    @wraps(view)
    def wrapper(request, subdomain, *args, **kwargs):
        restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        # An owner pressed "Log out all devices" after this login started.
        if not staff_sessions.session_is_current(request):
            logout(request)
            messages.info(request, _("You were logged out because the owner logged out all devices. Please log in again."))
            return redirect_to_login(request.get_full_path())
        if not user_can_manage(request.user, restaurant):
            raise PermissionDenied
        return view(request, subdomain, *args, **kwargs)
    return wrapper

def is_owner(user):
    """Owners have a staff profile with the Owner role (set by the platform operator in the admin).
    Superusers count as owners everywhere. Kitchen staff have the Kitchen staff role."""
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, "staff_profile", None)
    return profile is not None and profile.role == StaffProfile.OWNER


def owner_required(view):
    checked = staff_required(view)

    @wraps(view)
    def wrapper(request, subdomain, *args, **kwargs):
        user = request.user
        if user.is_authenticated and not is_owner(user):
            raise PermissionDenied
        return checked(request, subdomain, *args, **kwargs)
    return wrapper

# How many order ids one browser remembers (all restaurants together).
PLACED_ORDERS_LIMIT = 50


def session_order_ids(request):
    """The orders this browser placed. The only proof a customer has: there are no customer accounts."""
    return request.session.get("placed_orders", [])


def active_orders_for_session(request, restaurant):
    """Orders from this browser that are still in progress (not collected, cancelled or no-show).

    Scheduled orders can be up to 7 days ahead, so in-progress orders stay listed for
    that long plus a day, not just 12 hours.
    """
    ids = session_order_ids(request)
    if not ids:
        return []
    since = timezone.now() - timedelta(days=pickup_slots.DAYS_AHEAD + 1)
    orders = (
        Order.objects.filter(pk__in=ids, restaurant=restaurant, created_at__gte=since)
        .exclude(status__in=FINISHED_STATUSES)
        .order_by("-created_at")
    )
    result = []
    for order in orders:
        title = STATUS_MESSAGES.get(order.status, (order.get_status_display(), ""))[0]
        result.append({"order": order, "title": title, "token": make_order_token(order)})
    return result


def past_orders_for_session(request, restaurant):
    """Finished orders (collected, cancelled, no-show) from this browser, at this restaurant only."""
    ids = session_order_ids(request)
    if not ids:
        return Order.objects.none()
    return Order.objects.filter(pk__in=ids, restaurant=restaurant, status__in=FINISHED_STATUSES)


def past_order_label(order):
    """A short word for the customer, plus a reason when there is one."""
    if order.status == "collected":
        return _("Collected"), ""
    if order.status == "no_show":
        return _("Not collected"), ""
    if order.cancelled_by_customer:
        return _("You cancelled"), ""
    return _("Not accepted"), order.rejection_reason


# Limits against fake order floods (pranks or scripts). Mohammed chose these on 2026-12-10.
# A normal customer never hits them; staff can still reject the few fake orders that get through.
MAX_WAITING_ORDERS_PER_BROWSER = 3  # orders not yet accepted, from one browser, at one restaurant
MAX_ORDERS_PER_ADDRESS = 10  # orders from one internet address at one restaurant...
ORDERS_PER_ADDRESS_MINUTES = 30  # ...within this many minutes


def _address_order_key(request, restaurant):
    return f"orders-from:{restaurant.pk}:{client_ip(request)}"


def order_limit_error(request, restaurant):
    """The message to show when this customer may not place another order right now, else ""."""
    waiting = Order.objects.filter(
        pk__in=session_order_ids(request), restaurant=restaurant, status="pending"
    ).count()
    if waiting >= MAX_WAITING_ORDERS_PER_BROWSER:
        return _("You already have %(count)s orders waiting for the restaurant to accept them. "
                 "Please wait until one is accepted, or call the restaurant.") % {"count": waiting}
    # The browser limit can be dodged by clearing cookies, so also count by internet address.
    if cache.get(_address_order_key(request, restaurant), 0) >= MAX_ORDERS_PER_ADDRESS:
        return _("Too many orders from this connection in a short time. "
                 "Please try again later, or call the restaurant.")
    return ""


def count_order_from_address(request, restaurant):
    key = _address_order_key(request, restaurant)
    # add() starts the 30-minute clock on the first order; later orders don't extend it.
    cache.add(key, 0, ORDERS_PER_ADDRESS_MINUTES * 60)
    try:
        cache.incr(key)
    except ValueError:  # it expired a moment ago
        cache.set(key, 1, ORDERS_PER_ADDRESS_MINUTES * 60)


def get_cart_for_restaurant(request, subdomain):
    cart = request.session.get("cart", {})
    restaurant_cart = cart.get(subdomain, {})
    return restaurant_cart


def save_cart_for_restaurant(request, subdomain, restaurant_cart):
    cart = request.session.get("cart", {})
    cart[subdomain] = restaurant_cart
    request.session["cart"] = cart
    request.session.modified = True


def cart_items_for_restaurant(request, restaurant):
    """The cart's lines, checked again against the menu as it is now.

    A line whose dish is sold out or hidden, or whose choices are no longer valid
    (a choice sold out or deleted, a new required question), is left out.
    Each line: key, item, quantity, choices, unit_price (dish + extras), line_total.
    """
    cart = get_cart_for_restaurant(request, restaurant.subdomain)
    parsed = []
    for key, quantity in cart.items():
        found = dish_options.parse_key(key)
        try:
            quantity = int(quantity)
        except (TypeError, ValueError):
            continue
        if found and quantity > 0:
            parsed.append((key, found[0], found[1], quantity))

    menu_items = MenuItem.objects.filter(
        pk__in={item_id for _key, item_id, _c, _q in parsed},
        category__restaurant=restaurant, available=True, hidden=False,
    ).select_related("category").prefetch_related("option_groups__choices")
    by_id = {item.pk: item for item in menu_items}

    items = []
    total = Decimal("0.00")
    for key, item_id, choice_ids, quantity in parsed:
        menu_item = by_id.get(item_id)
        if menu_item is None:
            continue
        choices, errors = dish_options.check_choices(menu_item, choice_ids)
        if errors:
            continue
        unit_price = menu_item.price + dish_options.extras_total(choices)
        line_total = unit_price * quantity
        total += line_total
        items.append({
            "key": key,
            "item": menu_item,
            "quantity": quantity,
            "choices": choices,
            "unit_price": unit_price,
            "unit_price_display": f"${unit_price:.2f}",
            "line_total": line_total,
        })

    return items, total

def ordering_context(restaurant):
    """What menu, cart and checkout pages need to know about ordering right now.

    mode: open / paused / closed / last_orders / after_hours (see pickup_slots.ordering_mode).
    asap: can the customer pick "As soon as possible"?
    can_order: can they order at all (ASAP, or a time to schedule)?
    notice: the yellow note, empty when the restaurant is open.
    """
    now = timezone.now()
    mode = pickup_slots.ordering_mode(restaurant, now)
    return {
        "ordering_mode": mode,
        "asap_available": mode == pickup_slots.OPEN,
        "can_order": pickup_slots.can_take_orders(restaurant, now),
        "ordering_notice": pickup_slots.ordering_notice(restaurant, now),
    }

def cart_summary(count, total):
    """ "3 items · $12.50" in the customer's language (Arabic has six plural forms)."""
    items = ngettext("%(count)s item", "%(count)s items", count) % {"count": count}
    # The price is wrapped in invisible "left-to-right" marks (LRI ... PDI). Without them,
    # an Arabic browser shows "$18.50" as "18.50$" after Arabic words.
    return f"{items} · \u2066${total:.2f}\u2069"


@never_cache
@customer_language
def menu(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    lines, total = cart_items_for_restaurant(request, restaurant)
    # A dish with options can be on several lines (one per set of choices): count them all.
    qty = {}
    for line in lines:
        qty[line["item"].pk] = qty.get(line["item"].pk, 0) + line["quantity"]

    sections = []
    options = []  # the questions for each dish that has options, sent to the page as JSON
    for category in restaurant.categories.prefetch_related("items__option_groups__choices"):
        items = [i for i in category.items.all() if i.available and not i.hidden]
        for i in items:
            i.cart_qty = qty.get(i.pk, 0)
            i.has_options = bool(dish_options.groups_for(i))
            # A required question with every choice sold out: shown, but can't be added.
            i.can_add = dish_options.can_be_ordered(i)
            if i.has_options:
                options.append(dish_options.menu_data(i))
        if items:
            sections.append({"category": category, "items": items})

    return render(request, "ordering/menu.html", {
        "restaurant": restaurant,
        "sections": sections,
        "cart_count": sum(qty.values()),
        "cart_total": total,
        "cart_summary": cart_summary(sum(qty.values()), total),
        "my_orders": active_orders_for_session(request, restaurant),
        "has_past_orders": past_orders_for_session(request, restaurant).exists(),
        "show_staff_link": user_can_manage(request.user, restaurant),
        "dish_options": options,
        **ordering_context(restaurant),
    })

@require_http_methods(["POST"])
@customer_language
def add_to_cart(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    if not pickup_slots.can_take_orders(restaurant):
        return redirect("menu", subdomain=subdomain)
    item_id = request.POST.get("item_id")
    quantity = parse_quantity(request.POST.get("quantity", 1), 1)

    if quantity <= 0:
        return redirect("menu", subdomain=subdomain)

    menu_item = get_object_or_404(MenuItem, pk=item_id, available=True, hidden=False)
    if menu_item.category.restaurant != restaurant:
        return redirect("menu", subdomain=subdomain)
    if menu_item.option_groups.exists():
        return redirect("menu", subdomain=subdomain)  # choices are picked in the menu's panel (cart_add_with_options)

    cart = get_cart_for_restaurant(request, subdomain)
    cart[str(menu_item.pk)] = min(int(cart.get(str(menu_item.pk), 0)) + quantity, 99)
    save_cart_for_restaurant(request, subdomain, cart)
    return redirect("menu", subdomain=subdomain)


@customer_language
def cart(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    items, subtotal = cart_items_for_restaurant(request, restaurant)
    tax, total = cart_tax(restaurant, items, subtotal)
    return render(request, "ordering/cart.html", {
        "restaurant": restaurant,
        "items": items,
        "subtotal": subtotal,
        "tax": tax,
        "total": total,
        **ordering_context(restaurant),
    })

@require_http_methods(["POST"])
@customer_language
def update_cart(request, subdomain):
    """The cart page's − / + / Remove buttons. They send the line's key (older pages sent item_id)."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    key = request.POST.get("key") or request.POST.get("item_id")
    quantity = parse_quantity(request.POST.get("quantity", 0), 0)

    cart = get_cart_for_restaurant(request, subdomain)
    if key and str(key) in cart:
        key = str(key)
        if quantity <= 0:
            del cart[key]
        else:
            found = dish_options.parse_key(key)
            if not found or not MenuItem.objects.filter(pk=found[0], category__restaurant=restaurant).exists():
                return redirect("cart", subdomain=subdomain)
            cart[key] = quantity

    save_cart_for_restaurant(request, subdomain, cart)
    return redirect("cart", subdomain=subdomain)


@customer_language
def checkout(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    # Paused, closed or after hours still allow scheduled orders (the form refuses ASAP).
    if not pickup_slots.can_take_orders(restaurant):
        return redirect("menu", subdomain=subdomain)

    items, subtotal = cart_items_for_restaurant(request, restaurant)
    if not items:
        return redirect("menu", subdomain=subdomain)
    tax, total = cart_tax(restaurant, items, subtotal)

    form = CheckoutForm(request.POST or None, initial=request.session.get("customer", {}), restaurant=restaurant)
    limit_error = ""
    if request.method == "POST" and form.is_valid():
        limit_error = order_limit_error(request, restaurant)
    if request.method == "POST" and form.is_valid() and not limit_error:
        with transaction.atomic():
            order = Order.objects.create(
                restaurant=restaurant,
                customer_name=form.cleaned_data["customer_name"],
                phone_number=form.cleaned_data["phone_number"],
                customer_notes=form.cleaned_data["customer_notes"],
                pickup_time=form.cleaned_data["pickup_slot"],  # None means as soon as possible
                status="pending",
                payment_status="unpaid",
                subtotal=subtotal,
                tax_rate=restaurant.tax_rate,
                tax_amount=tax,
                total_price=total,
            )
            for line in items:
                order_item = OrderItem.objects.create(
                    order=order,
                    menu_item=line["item"],
                    quantity=line["quantity"],
                    unit_price=line["unit_price"],  # the dish price plus its extras
                )
                # Copy the choices as they are now, so later menu edits never change this order.
                OrderItemOption.objects.bulk_create([
                    OrderItemOption(order_item=order_item, group_name=choice.group.name, name=choice.name,
                                    name_ar=choice.name_ar, price=choice.price, sort_order=n)
                    for n, choice in enumerate(line["choices"], start=1)
                ])

        count_order_from_address(request, restaurant)
        request.session["customer"] = {
            "customer_name": form.cleaned_data["customer_name"],
            "phone_number": form.cleaned_data["phone_number"],
        }
        cart = get_cart_for_restaurant(request, subdomain)
        cart.clear()
        save_cart_for_restaurant(request, subdomain, cart)
        placed = request.session.get("placed_orders", [])
        placed.append(order.pk)
        request.session["placed_orders"] = placed[-PLACED_ORDERS_LIMIT:]
        request.session["last_order_id"] = order.pk
        return redirect("order_status", subdomain=subdomain, token=make_order_token(order))

    return render(request, "ordering/checkout.html", {
        "restaurant": restaurant,
        "items": items,
        "subtotal": subtotal,
        "tax": tax,
        "total": total,
        "form": form,
        "limit_error": limit_error,
        "opening_hours": pickup_slots.hours_label(restaurant),
        "days_ahead": pickup_slots.DAYS_AHEAD,
        **ordering_context(restaurant),
    })

def order_success(request, subdomain, order_id):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    order = get_object_or_404(Order, pk=order_id, restaurant=restaurant)
    if request.session.get("last_order_id") != order.pk:
        return redirect("menu", subdomain=subdomain)
    return redirect("order_status", subdomain=subdomain, token=make_order_token(order))


@staff_required
def restaurant_orders(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    context = orders_context(restaurant)
    context["is_owner"] = is_owner(request.user)
    return render(request, "ordering/orders.html", context)


@staff_required
def orders_partial(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    return render(request, "ordering/orders_list.html", orders_context(restaurant))


# Which status each status may move to. Anything not listed is refused.
# Finished statuses (collected, cancelled, no_show) are not keys, so they are final.
ALLOWED_TRANSITIONS = {
    "pending": {"confirmed", "cancelled"},
    "confirmed": {"ready", "cancelled", "no_show"},  # no_show only when order.can_be_no_show
    "ready": {"collected", "no_show"},
}


@staff_required
@require_http_methods(["POST"])
def update_order_status(request, subdomain, order_id):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    order = get_object_or_404(Order, pk=order_id, restaurant=restaurant)
    back = redirect("restaurant_orders", subdomain=subdomain)

    new_status = request.POST.get("status")
    reason = request.POST.get("rejection_reason", "").strip()[:200]

    # Only allowed moves. This also keeps finished orders final,
    # and stops a stale screen from skipping steps (e.g. New straight to Collected).
    if new_status not in ALLOWED_TRANSITIONS.get(order.status, set()):
        return back
    if new_status == "cancelled" and not reason:
        return back
    # A scheduled order more than an hour away cannot be marked ready yet.
    if new_status == "ready" and order.is_future:
        return back
    # An accepted order can only be a no-show once its pickup time is well past.
    if new_status == "no_show" and not order.can_be_no_show:
        return back

    now = timezone.now()
    changes = {"status": new_status, "updated_at": now}
    # Accepting an "as soon as possible" order needs a wait time from the list.
    # Scheduled orders already have a pickup time, so they don't.
    if new_status == "confirmed" and order.pickup_time is None:
        try:
            wait = int(request.POST.get("wait_minutes", ""))
        except ValueError:
            return back
        if wait not in ALLOWED_WAIT_MINUTES:
            return back
        changes["ready_at"] = promised_ready_time(now, wait)
    if new_status == "cancelled":
        changes["rejection_reason"] = reason
    if new_status == "collected":
        changes["payment_status"] = "paid"

    # Only changes the order if nobody else changed it since we loaded it.
    if Order.objects.filter(pk=order.pk, status=order.status).update(**changes):
        detail = ""
        if new_status == "confirmed" and "ready_at" in changes:
            with translation.override("en"):  # the saved history line stays in English
                detail = f"ready in {wait_label(wait)}"
        elif new_status == "cancelled":
            detail = reason
        action = {
            "confirmed": OrderEvent.ACCEPTED, "cancelled": OrderEvent.REJECTED, "ready": OrderEvent.READY,
            "collected": OrderEvent.COLLECTED, "no_show": OrderEvent.NO_SHOW,
        }[new_status]
        record_event(order, action, request.user, detail)
    return back

@staff_required
@require_http_methods(["POST"])
def delay_order(request, subdomain, order_id):
    """Push back the promised ready time of an accepted ASAP order by 10 minutes."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    order = get_object_or_404(Order, pk=order_id, restaurant=restaurant)
    back = redirect("restaurant_orders", subdomain=subdomain)
    if order.status != "confirmed" or order.ready_at is None:
        return back

    now = timezone.now()
    # If it is already late, count the 10 minutes from now, not from the missed time.
    start = max(order.ready_at, now)
    new_ready_at = promised_ready_time(start, DELAY_STEP_MINUTES)
    if new_ready_at > now + timedelta(minutes=MAX_WAIT_MINUTES):
        return back

    # Only changes the order if it is still accepted with the same promise we read,
    # so two quick taps (or two screens) add 10 minutes once each, never skip or overwrite.
    if Order.objects.filter(pk=order.pk, status="confirmed", ready_at=order.ready_at).update(
        ready_at=new_ready_at, updated_at=now,
    ):
        with translation.override("en"):  # the saved history line stays in English
            detail = f"now ready at {clock(new_ready_at)}"
        record_event(order, OrderEvent.DELAYED, request.user, detail)
    return back


@staff_required
@require_http_methods(["POST"])
def note_cancelled_order(request, subdomain, order_id):
    """Staff saw a customer's cancel: move it from the red box at the top down to Finished today."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    order = get_object_or_404(Order, pk=order_id, restaurant=restaurant)
    # .update() leaves updated_at alone, so the order keeps its place in Finished today.
    if Order.objects.filter(
        pk=order.pk, status="cancelled", rejection_reason=Order.CANCELLED_BY_CUSTOMER, cancel_noted_at__isnull=True,
    ).update(cancel_noted_at=timezone.now()):
        record_event(order, OrderEvent.NOTED, request.user)
    return redirect("restaurant_orders", subdomain=subdomain)


# Orders whose pickup time staff may still change. Ready and finished orders can't be moved.
CAN_CHANGE_PICKUP = ("pending", "confirmed")


@never_cache
@staff_required
def change_pickup_time(request, subdomain, order_id):
    """A customer called to change their pickup time: staff choose a new day and time.

    Uses the same slots as checkout (opening hours, 30-minute steps, up to 7 days ahead),
    checked again on the server. An "as soon as possible" order becomes a scheduled one.
    Only the time changes, never the items.
    """
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    order = get_object_or_404(Order, pk=order_id, restaurant=restaurant)
    back = redirect("restaurant_orders", subdomain=subdomain)
    if order.status not in CAN_CHANGE_PICKUP:
        messages.error(request, _("Order #%(number)s is %(status)s, so its pickup time can't be changed.")
                       % {"number": order.pk, "status": order.get_status_display().lower()})
        return back

    now = timezone.now()
    error = ""
    chosen = pickup_slots.slot_value(order.pickup_time) if order.pickup_time else ""
    if request.method == "POST":
        chosen = request.POST.get("pickup_slot", "")
        try:
            # Empty or "asap" isn't allowed here: staff must pick a real time.
            if chosen in ("", pickup_slots.ASAP):
                raise forms.ValidationError(_("Please choose a new pickup time."))
            new_time = pickup_slots.parse_pickup_choice(restaurant, chosen, now, staff=True)
        except forms.ValidationError as e:
            error = e.messages[0]
        else:
            # Only changes the order if it is still open and nobody changed its time since we read it,
            # so a stale screen can't overwrite a newer change or move a finished order.
            changed = Order.objects.filter(
                pk=order.pk, status__in=CAN_CHANGE_PICKUP,
                pickup_time=order.pickup_time, ready_at=order.ready_at,
            ).update(pickup_time=new_time, ready_at=None, updated_at=now,
                     # The customer must now confirm the new time or cancel.
                     time_change_asked_at=now, time_change_confirmed_at=None)
            if changed:
                with translation.override("en"):  # the saved history line stays in English
                    when = f"{date_format(timezone.localtime(new_time), 'D, M j')} at {clock(new_time)}"
                record_event(order, OrderEvent.TIME_CHANGED, request.user, f"to {when}")
                messages.success(request, _("Order #%(number)s (%(name)s): pickup is now %(when)s.") % {
                    "number": order.pk, "name": order.customer_name, "when": staff_when(new_time)})
            else:
                messages.error(request, _("Order #%(number)s changed on another screen, so the pickup time "
                                          "was not saved. Please check it and try again.") % {"number": order.pk})
            return back

    days = pickup_slots.schedule_days(restaurant, now, staff=True)
    chosen_day = next((d["key"] for d in days if any(s["value"] == chosen for s in d["slots"])),
                      days[0]["key"] if days else "")
    if order.pickup_time:
        current = staff_when(order.pickup_time)
    elif order.ready_at:
        current = _("As soon as possible, promised for %(time)s") % {"time": clock(order.ready_at)}
    else:
        current = _("As soon as possible")
    return render(request, "ordering/pickup_time.html", {
        "restaurant": restaurant,
        "order": order,
        "current": current,
        "days": days,
        "chosen_slot": chosen,
        "chosen_day": chosen_day,
        "error": error,
        "opening_hours": pickup_slots.hours_label(restaurant),
        "days_ahead": pickup_slots.DAYS_AHEAD,
    }, status=400 if error else 200)


@customer_language
def order_status(request, subdomain, token):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    order = order_from_token(restaurant, token)
    return render(request, "ordering/order_status.html", {
        "restaurant": restaurant,
        "order": order,
        "token": token,
        "data": order_status_payload(order),
    })


@customer_language
def order_status_data(request, subdomain, token):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    order = order_from_token(restaurant, token)
    return JsonResponse(order_status_payload(order))

@require_POST
@customer_language
def cancel_order(request, subdomain, token):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    order = order_from_token(restaurant, token)

    # One database statement: it only changes the order if it is still pending,
    # so it can never overwrite an Accept that happened a moment earlier.
    # Also allowed after an Accept while the customer is asked about a new pickup time.
    waiting = Q(status="confirmed", time_change_asked_at__isnull=False, time_change_confirmed_at__isnull=True)
    changed = Order.objects.filter(Q(status="pending") | waiting, pk=order.pk).update(
        status="cancelled",
        rejection_reason=Order.CANCELLED_BY_CUSTOMER,
        updated_at=timezone.now(),
    )
    if changed:
        record_event(order, OrderEvent.CUSTOMER_CANCELLED)
    if not changed:
        order.refresh_from_db()
        if order.status != "cancelled":
            messages.error(request, _("Sorry, too late to cancel: the restaurant has already accepted this order. Please call them."))
    return redirect("order_status", subdomain=subdomain, token=token)


@require_POST
@customer_language
def confirm_pickup_time(request, subdomain, token):
    """The customer accepts the new pickup time the restaurant chose."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    order = order_from_token(restaurant, token)
    changed = Order.objects.filter(
        pk=order.pk, status__in=["pending", "confirmed"],
        time_change_asked_at__isnull=False, time_change_confirmed_at__isnull=True,
    ).update(time_change_confirmed_at=timezone.now())
    if changed:
        record_event(order, OrderEvent.CUSTOMER_CONFIRMED_TIME)
        messages.success(request, _("Thank you. You confirmed the new pickup time."))
    return redirect("order_status", subdomain=subdomain, token=token)

@staff_required
@require_http_methods(["POST"])
def set_ordering_status(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    new_status = request.POST.get("ordering_status")
    if new_status in dict(Restaurant.ORDERING_CHOICES):
        restaurant.ordering_status = new_status
        # Closed ends by itself when the next opening day starts.
        restaurant.closed_until = pickup_slots.next_opening(restaurant) if new_status == "closed" else None
        restaurant.save(update_fields=["ordering_status", "closed_until"])
    status = pickup_slots.switch_status(restaurant)
    return JsonResponse({"ordering_status": status, "note": switch_note(restaurant, status)})


def switch_note(restaurant, status):
    """The small line under the kitchen's Open / Paused / Closed switch, in the staff member's language."""
    if status == "paused":
        return _("No orders for today until you press Open. Customers can still book later days.")
    if status == "closed":
        if restaurant.closed_until is None:
            return _("Closed until you press Open. Customers can still book later days.")
        until = timezone.localtime(restaurant.closed_until)
        return _("Closed for today. Opens again by itself %(day)s at %(time)s.") % {
            "day": date_format(until, "D"), "time": clock(until)}
    return ""

@require_http_methods(["POST"])
@customer_language
def cart_set(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    if not pickup_slots.can_take_orders(restaurant):
        return JsonResponse({"error": "closed"}, status=409)
    try:
        item_id = int(request.POST.get("item_id", ""))
    except ValueError:
        return JsonResponse({"error": "bad item"}, status=400)

    menu_item = get_object_or_404(
        MenuItem, pk=item_id, available=True, hidden=False, category__restaurant=restaurant
    )
    if menu_item.option_groups.exists():
        # Dishes with options are added through the choices panel (cart_add_with_options).
        return JsonResponse({"error": "options"}, status=400)
    quantity = max(0, min(parse_quantity(request.POST.get("quantity"), 0), 99))

    cart = get_cart_for_restaurant(request, subdomain)
    if quantity == 0:
        cart.pop(str(menu_item.pk), None)
    else:
        cart[str(menu_item.pk)] = quantity
    save_cart_for_restaurant(request, subdomain, cart)

    lines, total = cart_items_for_restaurant(request, restaurant)
    count = sum(line["quantity"] for line in lines)
    return JsonResponse({
        "quantity": quantity,
        "count": count,
        "total": f"{total:.2f}",
        "summary": cart_summary(count, total),
    })

def cart_counts(request, restaurant, item_id=None):
    lines, total = cart_items_for_restaurant(request, restaurant)
    count = sum(line["quantity"] for line in lines)
    return {
        "item_quantity": sum(line["quantity"] for line in lines if line["item"].pk == item_id),
        "count": count,
        "total": f"{total:.2f}",
        "summary": cart_summary(count, total),
    }


@require_http_methods(["POST"])
@customer_language
def cart_add_with_options(request, subdomain):
    """The menu's choices panel: add a dish with the customer's choices (sent as "choice", repeated).

    Everything is checked here again: the panel only helps, it decides nothing.
    The same dish with the same choices adds to that line; other choices make a new line.
    """
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    if not pickup_slots.can_take_orders(restaurant):
        return JsonResponse({"error": "closed"}, status=409)
    try:
        item_id = int(request.POST.get("item_id", ""))
        choice_ids = list(dict.fromkeys(int(c) for c in request.POST.getlist("choice")))
    except ValueError:
        return JsonResponse({"error": "bad item"}, status=400)
    menu_item = get_object_or_404(
        MenuItem.objects.prefetch_related("option_groups__choices"),
        pk=item_id, available=True, hidden=False, category__restaurant=restaurant,
    )
    if len(choice_ids) > dish_options.MAX_CHOICES_PER_LINE:
        return JsonResponse({"error": "bad item"}, status=400)
    choices, errors = dish_options.check_choices(menu_item, choice_ids)
    if errors:
        return JsonResponse({"errors": errors}, status=400)
    quantity = max(1, parse_quantity(request.POST.get("quantity"), 1))

    key = dish_options.make_key(menu_item.pk, [c.pk for c in choices])
    cart = get_cart_for_restaurant(request, subdomain)
    cart[key] = min(int(cart.get(key, 0)) + quantity, 99)
    save_cart_for_restaurant(request, subdomain, cart)
    return JsonResponse(cart_counts(request, restaurant, menu_item.pk))


@never_cache
@customer_language
def past_orders(request, subdomain):
    """The customer's finished orders at this restaurant, newest first.

    Only orders placed from this browser are shown (they are remembered in the session),
    so nobody can see someone else's orders, and orders from other restaurants never show.
    """
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    orders = past_orders_for_session(request, restaurant).prefetch_related("items__menu_item", "items__options").order_by("-created_at")
    rows = []
    for order in orders:
        label, reason = past_order_label(order)
        rows.append({"order": order, "label": label, "reason": reason})
    return render(request, "ordering/past_orders.html", {
        "restaurant": restaurant,
        "rows": rows,
        "has_active_orders": bool(active_orders_for_session(request, restaurant)),
    })


@never_cache
@customer_language
def find_order(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    form = FindOrderForm(request.POST or None)
    error = ""
    results = []

    if request.method == "POST" and form.is_valid():
        key = "find-order:" + client_ip(request)
        if cache.get(key, 0) >= 8:
            error = _("Too many attempts. Please wait a few minutes and try again.")
        else:
            wanted = digits_tail(form.cleaned_data["phone_number"])
            since = timezone.now() - timedelta(hours=12)
            recent = (
                Order.objects.filter(restaurant=restaurant, created_at__gte=since)
                .exclude(phone_number="")
                .order_by("-created_at")
            )
            matches = [o for o in recent if digits_tail(o.phone_number) == wanted]

            if len(matches) == 1:
                return redirect("order_status", subdomain=subdomain, token=make_order_token(matches[0]))

            if matches:
                for o in matches:
                    title = STATUS_MESSAGES.get(o.status, (o.get_status_display(), ""))[0]
                    results.append({"order": o, "title": title, "token": make_order_token(o)})
            else:
                cache.add(key, 0, 15 * 60)
                try:
                    cache.incr(key)
                except ValueError:
                    cache.set(key, 1, 15 * 60)
                error = _("We couldn't find an order from the last 12 hours with that number. Please check it and try again.")

    return render(request, "ordering/find_order.html", {
        "restaurant": restaurant,
        "form": form,
        "error": error,
        "results": results,
    })

@never_cache
def staff_logout(request):
    """Log a staff member out.

    The Log out button posts here: we log out and go to the login page with a
    "You've logged out" note. Typing /logout/ in the address bar (a GET) shows a
    small page with a Log out button instead of a blank error page. Logging out
    on a plain GET is unsafe (any link or image could log staff out), which is
    why Django only logs out on POST.
    """
    if request.method == "POST":
        logout(request)
        messages.success(request, _("You've logged out."))
        return redirect("login")
    if not request.user.is_authenticated:
        return redirect("login")
    return render(request, "ordering/logout.html")


# ---- Owner: Staff page ----
# Owners add kitchen staff logins, set new passwords and switch accounts off, without the admin.
# Owner accounts are still made by the platform operator in /admin/, so an owner can't
# create another owner or lock one out.

def can_manage_login(request, profile):
    """An owner may manage kitchen staff of their restaurant, and their own password."""
    return profile.role == StaffProfile.KITCHEN or profile.user_id == request.user.pk


@owner_required
def staff_page(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    form = StaffAddForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        with transaction.atomic():
            user = get_user_model().objects.create_user(
                username=d["username"], password=d["password1"],
                first_name=d["first_name"].strip(), last_name=d["last_name"].strip(),
            )
            StaffProfile.objects.create(user=user, restaurant=restaurant, role=StaffProfile.KITCHEN)
        messages.success(request, _('Added %(name)s. They log in with the username "%(username)s" and the password you chose.')
                         % {"name": user.get_full_name() or user.username, "username": user.username})
        return redirect("staff_page", subdomain=subdomain)
    staff = restaurant.staff.select_related("user").order_by("-role", "user__first_name", "user__username")
    rows = [{"profile": p, "can_manage": can_manage_login(request, p), "is_me": p.user_id == request.user.pk}
            for p in staff]
    return render(request, "ordering/staff.html", {"restaurant": restaurant, "rows": rows, "form": form},
                  status=400 if form.errors else 200)


def _staff_profile_or_404(request, restaurant, pk):
    profile = get_object_or_404(StaffProfile.objects.select_related("user"), pk=pk, restaurant=restaurant)
    if not can_manage_login(request, profile):
        raise PermissionDenied
    return profile


@owner_required
def staff_password(request, subdomain, pk):
    """Set a new password. That person is logged out everywhere (unless it is you, on this device)."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    profile = _staff_profile_or_404(request, restaurant, pk)
    user = profile.user
    form = StaffPasswordForm(request.POST or None, user=user)
    if request.method == "POST" and form.is_valid():
        user.set_password(form.cleaned_data["password1"])
        user.save(update_fields=["password"])
        if user.pk == request.user.pk:
            update_session_auth_hash(request, user)  # stay logged in here
        messages.success(request, _("New password saved for %(name)s. Their other logins were ended; they log in again "
                                    "with the new password.") % {"name": user.get_full_name() or user.username})
        return redirect("staff_page", subdomain=subdomain)
    return render(request, "ordering/staff_password.html",
                  {"restaurant": restaurant, "person": user, "form": form}, status=400 if form.errors else 200)


@owner_required
@require_POST
def staff_set_active(request, subdomain, pk):
    """Switch a kitchen login off (someone left) or back on. Off = can't log in, and logged out now.
    The account is kept, so the order history still shows their name."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    profile = _staff_profile_or_404(request, restaurant, pk)
    if profile.user_id == request.user.pk:
        raise PermissionDenied  # you can't switch yourself off
    user = profile.user
    user.is_active = request.POST.get("active") == "1"
    user.save(update_fields=["is_active"])
    name = user.get_full_name() or user.username
    messages.success(request, (_("%(name)s can log in again.") if user.is_active
                               else _("%(name)s is switched off and can't log in. Their name stays in the order history."))
                     % {"name": name})
    return redirect("staff_page", subdomain=subdomain)


@owner_required
def log_out_devices(request, subdomain):
    """Owner: end every staff login of this restaurant, on every phone, tablet and computer.

    Use it when someone may know a password they shouldn't, or a device was lost.
    This browser stays logged in.
    """
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    if request.method == "POST":
        staff_sessions.log_out_all_devices(restaurant, keep_request=request)
        messages.success(request, _("Done. Everyone else was logged out on all devices. They need to log in again."))
        return redirect("restaurant_orders", subdomain=subdomain)
    staff = restaurant.staff.select_related("user").order_by("role", "user__username")
    return render(request, "ordering/log_out_devices.html", {"restaurant": restaurant, "staff": staff})


@require_POST
def set_staff_language(request):
    """The English / العربية button on the kitchen and owner pages (and the login page).

    Saves the choice for this staff member (or this superuser's session) and in this
    browser, then goes back to the same page. See ordering/staff_language.py.
    """
    language = request.POST.get("language")
    back = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()},
                                           require_https=request.is_secure()):
        back = reverse("staff_home")
    response = redirect(back)
    if language not in staff_lang.SUPPORTED:
        return response
    user = request.user
    if user.is_authenticated:
        profile = getattr(user, "staff_profile", None)
        if profile is not None:
            StaffProfile.objects.filter(pk=profile.pk).update(language=language)
        else:
            request.session[staff_lang.SESSION_KEY] = language
    response.set_cookie(staff_lang.COOKIE_NAME, language, max_age=staff_lang.COOKIE_AGE,
                        secure=request.is_secure(), httponly=True, samesite="Lax")
    return response


@login_required
def staff_home(request):
    profile = getattr(request.user, "staff_profile", None)
    if profile:
        return redirect("restaurant_orders", subdomain=profile.restaurant.subdomain)
    if request.user.is_superuser:
        # A superuser isn't tied to one restaurant. With one restaurant, go straight
        # to its orders; with several, let them pick (the admin is linked from there).
        restaurants = list(Restaurant.objects.order_by("name"))
        if len(restaurants) == 1:
            return redirect("restaurant_orders", subdomain=restaurants[0].subdomain)
        return render(request, "ordering/pick_restaurant.html", {"restaurants": restaurants})
    # Logged in, but nobody linked this account to a restaurant (no staff profile in the admin).
    return render(request, "ordering/not_linked.html", status=403)

@never_cache
@staff_required
def menu_availability(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    owner = is_owner(request.user)
    categories = list(restaurant.categories.order_by("sort_order", "pk").prefetch_related("items__option_groups"))
    sections = []
    for i, category in enumerate(categories):
        # Hidden dishes are the owner's business: kitchen staff don't see them at all.
        items = [item for item in category.items.all() if owner or not item.hidden]
        # Kitchen staff only need categories with dishes; owners also see empty ones, to fill or delete them.
        if items or owner:
            sections.append({
                "category": category, "items": items,
                "first": i == 0, "last": i == len(categories) - 1,
            })
    return render(request, "ordering/menu_availability.html", {
        "restaurant": restaurant,
        "sections": sections,
        "is_owner": owner,
        "has_categories": bool(categories),
        "week": pickup_slots.week_summary(restaurant),
        "next_closed": restaurant.closed_dates.filter(date__gte=timezone.localdate())[:3],
        "language_name": _("Arabic") if restaurant.default_language == "ar" else _("English"),
        "option_groups": [g for g in restaurant.option_groups.prefetch_related("choices") if g.choices.all()],
    })


def day_hours_forms(restaurant, data=None):
    """Seven DayHoursForm rows, Monday first, filled in with the hours that apply now."""
    hours = pickup_slots.Hours(restaurant, None, None)
    forms_ = []
    for weekday, _name in DayHours.WEEKDAYS:
        current = hours.for_weekday(weekday)
        initial = {"closed": True} if current is None else {"opens_at": current[0], "closes_at": current[1]}
        forms_.append(DayHoursForm(data, weekday=weekday, initial=initial))
    return forms_


def settings_page(request, restaurant, form, week, closed_form, current_urls):
    return render(request, "ordering/restaurant_settings.html", {
        "restaurant": restaurant,
        "form": form,
        "week": week,
        "closed_form": closed_form,
        "closed_dates": restaurant.closed_dates.filter(date__gte=timezone.localdate()),
        "logo_url": current_urls["logo"],
        "cover_url": current_urls["cover_image"],
    })


def picture_urls(restaurant):
    return {f: getattr(restaurant, f).url if getattr(restaurant, f) else "" for f in ("logo", "cover_image")}


@never_cache
@owner_required
def restaurant_settings(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    pictures = ("logo", "cover_image")
    # Read these before the form runs: a form with errors still copies typed values onto restaurant.
    old_files = {f: getattr(restaurant, f).name or "" for f in pictures}
    current_urls = picture_urls(restaurant)
    if request.method == "POST":
        form = RestaurantSettingsForm(request.POST, request.FILES, instance=restaurant)
        week = day_hours_forms(restaurant, request.POST)
        if form.is_valid() and all(day.is_valid() for day in week):
            with transaction.atomic():
                restaurant = form.save(commit=False)
                for f in pictures:
                    if form.cleaned_data.get(f"remove_{f}") and f not in request.FILES:
                        setattr(restaurant, f, None)
                restaurant.save()
                for day in week:
                    closed = day.cleaned_data["closed"]
                    DayHours.objects.update_or_create(
                        restaurant=restaurant, weekday=day.weekday,
                        defaults={
                            "closed": closed,
                            "opens_at": None if closed else day.cleaned_data["opens_at"],
                            "closes_at": None if closed else day.cleaned_data["closes_at"],
                        },
                    )
            # Delete replaced or removed files only after the new ones are safely saved.
            for f in pictures:
                if old_files[f] and getattr(restaurant, f).name != old_files[f]:
                    getattr(restaurant, f).storage.delete(old_files[f])
            messages.success(request, _("Settings saved."))
            return redirect("menu_availability", subdomain=subdomain)
        # A form with errors still copied the typed values onto restaurant; show the saved name and colour.
        restaurant = Restaurant.objects.get(pk=restaurant.pk)
    else:
        form = RestaurantSettingsForm(instance=restaurant)
        week = day_hours_forms(restaurant)
    return settings_page(request, restaurant, form, week, ClosedDateForm(restaurant=restaurant), current_urls)


@require_POST
@owner_required
def closed_date_add(request, subdomain):
    """Saved straight away, separately from the rest of the Settings page."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    closed_form = ClosedDateForm(request.POST, restaurant=restaurant)
    if closed_form.is_valid():
        closed = closed_form.save(commit=False)
        closed.restaurant = restaurant
        closed.save()
        messages.success(request, _("Closed on %(day)s. Customers can't pick pickup times that day.") % {"day": date_format(closed.date, "l, F j")},
                         extra_tags="closed-days")
        return redirect(reverse("restaurant_settings", kwargs={"subdomain": subdomain}) + "#closed-days")
    return settings_page(request, restaurant, RestaurantSettingsForm(instance=restaurant),
                         day_hours_forms(restaurant), closed_form, picture_urls(restaurant))


@require_POST
@owner_required
def closed_date_remove(request, subdomain, pk):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    closed = get_object_or_404(ClosedDate, pk=pk, restaurant=restaurant)
    closed.delete()
    messages.success(request, _("%(day)s is a normal day again.") % {"day": date_format(closed.date, "l, F j")}, extra_tags="closed-days")
    return redirect(reverse("restaurant_settings", kwargs={"subdomain": subdomain}) + "#closed-days")


def back_to_category(subdomain, category):
    url = reverse("menu_availability", kwargs={"subdomain": subdomain})
    return redirect(f"{url}#cat-{category.pk}" if category else url)


def category_page(request, restaurant, category):
    """Shared by "Add category" and "Rename category"."""
    saved_name = category.name
    if request.method == "POST":
        form = CategoryForm(request.POST, instance=category, restaurant=restaurant)
        if form.is_valid():
            category = form.save(commit=False)
            if category.pk is None:
                category.restaurant = restaurant
                last = restaurant.categories.order_by("-sort_order").first()
                category.sort_order = (last.sort_order + 1) if last else 1
            category.save()
            messages.success(request, _("Saved %(name)s.") % {"name": category.name})
            return back_to_category(restaurant.subdomain, category)
    else:
        form = CategoryForm(instance=category, restaurant=restaurant)
    return render(request, "ordering/category_form.html", {
        "restaurant": restaurant,
        "form": form,
        "category_pk": category.pk,
        "saved_name": saved_name,
        "is_new": category.pk is None,
        "dish_count": category.items.count() if category.pk else 0,
    })


@never_cache
@owner_required
def category_add(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    return category_page(request, restaurant, MenuCategory())


@never_cache
@owner_required
def category_edit(request, subdomain, pk):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    category = get_object_or_404(MenuCategory, pk=pk, restaurant=restaurant)
    return category_page(request, restaurant, category)


@require_POST
@owner_required
def category_move(request, subdomain, pk):
    """Move a category one place up or down. Customers see categories in this order."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    category = get_object_or_404(MenuCategory, pk=pk, restaurant=restaurant)
    with transaction.atomic():
        ordered = list(restaurant.categories.select_for_update().order_by("sort_order", "pk"))
        i = next(n for n, c in enumerate(ordered) if c.pk == category.pk)
        j = i - 1 if request.POST.get("direction") == "up" else i + 1
        if 0 <= j < len(ordered):
            ordered[i], ordered[j] = ordered[j], ordered[i]
        # Number them 1, 2, 3... so old categories that all had 0 get a clear order too.
        for n, c in enumerate(ordered, start=1):
            if c.sort_order != n:
                c.sort_order = n
                c.save(update_fields=["sort_order"])
    return back_to_category(subdomain, category)


@require_POST
@owner_required
def category_delete(request, subdomain, pk):
    """Only empty categories can be deleted: deleting a category would delete its dishes too."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    category = get_object_or_404(MenuCategory, pk=pk, restaurant=restaurant)
    if category.items.exists():
        messages.error(request, _("%(name)s still has dishes. Move them to another category first.") % {"name": category.name})
        return back_to_category(subdomain, category)
    category.delete()
    messages.success(request, _("Deleted %(name)s.") % {"name": category.name})
    return back_to_category(subdomain, None)


def save_dish_form(request, restaurant, item):
    """Shared by "Add dish" and "Edit dish". Returns a redirect when saved, else the page."""
    old_photo = item.photo.name if item.pk and item.photo else ""
    # Read these before the form runs: a form with errors still copies the typed values onto item.
    saved_name = item.name
    saved_photo_url = item.photo.url if old_photo else ""
    if request.method == "POST":
        form = DishForm(request.POST, request.FILES, instance=item, restaurant=restaurant)
        if form.is_valid():
            dish = form.save(commit=False)
            new_upload = "photo" in request.FILES
            if form.cleaned_data.get("remove_photo") and not new_upload:
                dish.photo = None
            with transaction.atomic():
                dish.save()
                if "option_groups" in form.cleaned_data:
                    dish.option_groups.set(form.cleaned_data["option_groups"])
            # Delete the old photo file only after the new one is safely saved.
            if old_photo and (new_upload or not dish.photo):
                dish.photo.storage.delete(old_photo)
            messages.success(request, _("Saved %(name)s.") % {"name": dish.name})
            back = reverse("menu_availability", kwargs={"subdomain": restaurant.subdomain})
            return redirect(f"{back}#item-{dish.pk}")
    else:
        form = DishForm(instance=item, restaurant=restaurant)
    return render(request, "ordering/dish_form.html", {
        "restaurant": restaurant,
        "form": form,
        "has_option_groups": restaurant.option_groups.exists(),
        "item_pk": item.pk,
        "saved_name": saved_name,
        "saved_photo_url": saved_photo_url,
        "is_new": item.pk is None,
    })


@require_POST
@owner_required
def dish_set_hidden(request, subdomain, pk):
    """The Hide / Show again buttons. Hidden dishes stay in the database so old orders still work."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    item = get_object_or_404(MenuItem, pk=pk, category__restaurant=restaurant)
    item.hidden = request.POST.get("hidden") == "1"
    item.save(update_fields=["hidden"])
    if item.hidden:
        messages.success(request, _("%(name)s is hidden. Customers won't see it until you show it again.") % {"name": item.name})
    else:
        messages.success(request, _("%(name)s is back on the menu.") % {"name": item.name})
    url = reverse("menu_availability", kwargs={"subdomain": subdomain})
    return redirect(f"{url}#item-{item.pk}")


@never_cache
@owner_required
def dish_add(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    if not restaurant.categories.exists():
        messages.error(request, _("Add a category first (for example Mains or Drinks), then add dishes to it."))
        return redirect("category_add", subdomain=subdomain)
    item = MenuItem()
    category_id = request.GET.get("category")
    if category_id and category_id.isdigit():
        item.category = restaurant.categories.filter(pk=category_id).first()
    return save_dish_form(request, restaurant, item)


@never_cache
@owner_required
def dish_edit(request, subdomain, pk):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    item = get_object_or_404(MenuItem, pk=pk, category__restaurant=restaurant)
    return save_dish_form(request, restaurant, item)


@staff_required
@require_http_methods(["POST"])
def set_choice_availability(request, subdomain):
    """The Sold out page's switch for one option choice (kitchen staff and owners)."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    try:
        choice_id = int(request.POST.get("choice_id", ""))
    except ValueError:
        return JsonResponse({"error": "bad choice"}, status=400)
    choice = get_object_or_404(OptionChoice, pk=choice_id, group__restaurant=restaurant)
    choice.available = request.POST.get("available") == "1"
    choice.save(update_fields=["available"])
    return JsonResponse({"available": choice.available})


# ---- Add-ons and options: the owner's "Options" pages ----

def options_url(subdomain, group=None):
    url = reverse("option_groups", kwargs={"subdomain": subdomain})
    return f"{url}#group-{group.pk}" if group else url


@never_cache
@owner_required
def option_groups(request, subdomain):
    """Every option group of this restaurant, with its choices and the dishes that use it."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    groups = list(restaurant.option_groups.prefetch_related("choices", "items"))
    for i, group in enumerate(groups):
        group.first, group.last = i == 0, i == len(groups) - 1
        group.dish_names = sorted(item.name for item in group.items.all())
    return render(request, "ordering/option_groups.html", {"restaurant": restaurant, "groups": groups})


def dish_sections_for(restaurant, selected_ids):
    """The restaurant's dishes by category, each marked ticked or not, for the group page's tick list."""
    sections = []
    for category in restaurant.categories.order_by("sort_order", "pk").prefetch_related("items"):
        items = sorted(category.items.all(), key=lambda item: item.name.lower())
        if items:
            sections.append({
                "category": category,
                "items": [{"item": item, "checked": str(item.pk) in selected_ids} for item in items],
            })
    return sections


def option_group_page(request, restaurant, group):
    """Shared by "Add option group" and "Edit option group": the group, its choices and its dishes."""
    saved_name = group.name
    if request.method == "POST":
        form = OptionGroupForm(request.POST, instance=group, restaurant=restaurant)
        choices = OptionChoiceFormSet(request.POST, instance=group, prefix="choices",
                                      form_kwargs={"restaurant": restaurant})
        if form.is_valid() and choices.is_valid():
            with transaction.atomic():
                group = form.save(commit=False)
                if group.pk is None:
                    group.restaurant = restaurant
                    last = restaurant.option_groups.order_by("-sort_order").first()
                    group.sort_order = (last.sort_order + 1) if last else 1
                group.save()
                form.save_m2m()  # the ticked dishes
                choices.instance = group
                choices.save()
                # Keep the choices in the order of the rows on the page.
                position = 0
                for row in choices.forms:
                    choice = row.instance
                    if choice.pk and row not in choices.deleted_forms:
                        position += 1
                        if choice.sort_order != position:
                            choice.sort_order = position
                            choice.save(update_fields=["sort_order"])
            messages.success(request, _("Saved %(name)s.") % {"name": group.name})
            return redirect(options_url(restaurant.subdomain, group))
        selected = set(request.POST.getlist("items"))
    else:
        form = OptionGroupForm(instance=group, restaurant=restaurant)
        choices = OptionChoiceFormSet(instance=group, prefix="choices", form_kwargs={"restaurant": restaurant})
        selected = {str(pk) for pk in group.items.values_list("pk", flat=True)} if group.pk else set()
    return render(request, "ordering/option_group_form.html", {
        "restaurant": restaurant,
        "form": form,
        "choices": choices,
        "dish_sections": dish_sections_for(restaurant, selected),
        "group_pk": group.pk,
        "saved_name": saved_name,
        "is_new": group.pk is None,
    })


@never_cache
@owner_required
def option_group_add(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    return option_group_page(request, restaurant, OptionGroup())


@never_cache
@owner_required
def option_group_edit(request, subdomain, pk):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    group = get_object_or_404(OptionGroup, pk=pk, restaurant=restaurant)
    return option_group_page(request, restaurant, group)


@require_POST
@owner_required
def option_group_delete(request, subdomain, pk):
    """Deletes the group and its choices, and takes it off every dish.

    Safe for old orders: they keep their own copy of the choice names and prices.
    """
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    group = get_object_or_404(OptionGroup, pk=pk, restaurant=restaurant)
    group.delete()
    messages.success(request, _("Deleted %(name)s.") % {"name": group.name})
    return redirect(options_url(subdomain))


@require_POST
@owner_required
def option_group_move(request, subdomain, pk):
    """Move a group one place up or down. Customers see a dish's groups in this order."""
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    group = get_object_or_404(OptionGroup, pk=pk, restaurant=restaurant)
    with transaction.atomic():
        ordered = list(restaurant.option_groups.select_for_update().order_by("sort_order", "pk"))
        i = next(n for n, g in enumerate(ordered) if g.pk == group.pk)
        j = i - 1 if request.POST.get("direction") == "up" else i + 1
        if 0 <= j < len(ordered):
            ordered[i], ordered[j] = ordered[j], ordered[i]
        for n, g in enumerate(ordered, start=1):
            if g.sort_order != n:
                g.sort_order = n
                g.save(update_fields=["sort_order"])
    return redirect(options_url(subdomain, group))


@staff_required
@require_http_methods(["POST"])
def set_item_availability(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    try:
        item_id = int(request.POST.get("item_id", ""))
    except ValueError:
        return JsonResponse({"error": "bad item"}, status=400)

    item = get_object_or_404(MenuItem, pk=item_id, category__restaurant=restaurant)
    item.available = request.POST.get("available") == "1"
    item.save(update_fields=["available"])
    return JsonResponse({"available": item.available})

@never_cache
@owner_required
def import_upload(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    error = ""
    if request.method == "POST":
        upload = request.FILES.get("file")
        if not upload:
            error = "Please choose a file."
        else:
            try:
                rows, option_rows = menu_import.read_file(upload.read(menu_import.MAX_BYTES + 1), upload.name)
            except menu_import.ImportFileError as exc:
                error = str(exc)
            else:
                draft = MenuImport.objects.create(
                    restaurant=restaurant, created_by=request.user,
                    filename=upload.name[:200], rows=rows, option_rows=option_rows,
                )
                return redirect("import_review", subdomain=subdomain, pk=draft.pk)

    return render(request, "ordering/import_upload.html", {
        "restaurant": restaurant,
        "error": error,
        "recent": restaurant.imports.filter(status="applied")[:5],
    })


@never_cache
@owner_required
def import_review(request, subdomain, pk):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    draft = get_object_or_404(MenuImport, pk=pk, restaurant=restaurant, status="draft")
    mark_missing = False
    rows = draft.rows
    # The Options sheet is shown, not edited here: to change it, fix the file and upload again.
    option_groups = menu_import.option_groups_from_rows(draft.option_rows)
    option_errors = sum(len(g["errors"]) for g in option_groups)
    # Dishes may name groups from the file or groups the restaurant already has.
    known_groups = {g["name"].lower() for g in option_groups} | {
        name.lower() for name in restaurant.option_groups.values_list("name", flat=True)}

    if request.method == "POST":
        rows = menu_import.rows_from_post(request.POST)
        mark_missing = request.POST.get("mark_missing") == "on"
        draft.rows = rows
        draft.save(update_fields=["rows"])
        results = menu_import.validate_rows(rows, known_groups)
        if (request.POST.get("action") == "confirm" and rows and not option_errors
                and not any(r["errors"] for r in results)):
            stats = menu_import.apply_rows(restaurant, rows, mark_missing, option_groups)
            draft.status = "applied"
            draft.summary = stats["text"]
            draft.save(update_fields=["status", "summary"])
            messages.success(request, _("Menu imported: %(summary)s.") % {"summary": stats["text"]})
            return redirect("import_upload", subdomain=subdomain)
    else:
        results = menu_import.validate_rows(rows, known_groups)

    view_rows = [
        dict(row, i=i, errors=res["errors"], warnings=res["warnings"])
        for i, (row, res) in enumerate(zip(rows, results))
    ]
    extra_rows = [
        {"i": len(rows) + k, "category": "", "name": "", "description": "", "price": "",
         "category_ar": "", "name_ar": "", "description_ar": "", "options": "",
         "available": True, "errors": [], "warnings": []}
        for k in range(5)
    ]
    return render(request, "ordering/import_review.html", {
        "restaurant": restaurant,
        "draft": draft,
        "rows": view_rows,
        "extra_rows": extra_rows,
        "count": len(rows) + len(extra_rows),
        "error_count": sum(1 for r in results if r["errors"]),
        "mark_missing": mark_missing,
        "option_groups": option_groups,
        "option_errors": option_errors,
        # Show the Options column when the file had it, or the restaurant uses options.
        "show_options": bool(option_groups) or any(r.get("options") for r in rows)
        or restaurant.option_groups.exists(),
        "existing_group_names": sorted(restaurant.option_groups.values_list("name", flat=True)),
    })


@owner_required
def import_template(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="menu-template.csv"'
    response.write("\ufeff")
    writer = csv.writer(response)
    rows = [
        ["category", "name", "description", "price"],
        ["Mains", "Chicken Rice Bowl", "Grilled chicken, herb rice", "12.99"],
        ["Mains", "Falafel Wrap", "Crisp falafel, tahini", "9.50"],
        ["Drinks", "Mint Lemonade", "", "3.50"],
    ]
    groups = list(restaurant.option_groups.values_list("name", flat=True)[:2])
    if groups:
        # Only when the restaurant has option groups: a CSV file can name groups that already exist.
        example = ", ".join(groups)
        rows = [row + [extra] for row, extra in zip(rows, ["options", example, "", ""])]
    if restaurant.arabic_enabled:
        # Optional Arabic versions; leave them blank to show English.
        arabic = [
            ["category (arabic)", "name (arabic)", "description (arabic)"],
            ["الأطباق الرئيسية", "صحن رز بالدجاج", "دجاج مشوي مع رز بالأعشاب"],
            ["", "لفافة فلافل", "فلافل مقرمشة مع طحينة"],
            ["", "", ""],
        ]
        rows = [row + extra for row, extra in zip(rows, arabic)]
    writer.writerows(rows)
    return response

@owner_required
def import_template_xlsx(request, subdomain):
    """An Excel template with a Menu sheet and an Options sheet (add-ons)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    arabic = restaurant.arabic_enabled
    book = Workbook()
    menu = book.active
    menu.title = "Menu"
    menu_rows = [
        ["category", "name", "description", "price", "options"],
        ["Mains", "Chicken Rice Bowl", "Grilled chicken, herb rice", "12.99", "Spice level, Extras"],
        ["Mains", "Falafel Wrap", "Crisp falafel, tahini", "9.50", "Spice level"],
        ["Drinks", "Mint Lemonade", "", "3.50", ""],
    ]
    if arabic:
        extra = [["category (arabic)", "name (arabic)", "description (arabic)"],
                 ["الأطباق الرئيسية", "صحن رز بالدجاج", "دجاج مشوي مع رز بالأعشاب"],
                 ["", "لفافة فلافل", "فلافل مقرمشة مع طحينة"], ["", "", ""]]
        menu_rows = [row + more for row, more in zip(menu_rows, extra)]
    options = book.create_sheet("Options")
    option_rows = [
        ["group", "rule", "up to", "choice", "price"],
        ["Spice level", "required", 1, "Mild", 0],
        ["", "", "", "Medium", 0],
        ["", "", "", "Hot", 0],
        ["Extras", "optional", 2, "Extra cheese", 1.00],
        ["", "", "", "Add egg", 1.50],
        ["", "", "", "Extra sauce", 0.50],
    ]
    if arabic:
        extra = [["group (arabic)", "choice (arabic)"], ["درجة الحرارة", "خفيف"], ["", "وسط"], ["", "حار"],
                 ["إضافات", "جبنة إضافية"], ["", "بيضة"], ["", "صوص إضافي"]]
        option_rows = [row + more for row, more in zip(option_rows, extra)]
    for sheet, rows in ((menu, menu_rows), (options, option_rows)):
        for row in rows:
            sheet.append(row)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = 22
    buf = BytesIO()
    book.save(buf)
    response = HttpResponse(buf.getvalue(),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="menu-template.xlsx"'
    return response


MAX_DISH_PHOTO = 10 * 1024 * 1024


def valid_dish_photo(upload):
    from PIL import Image
    try:
        img = Image.open(upload)
        fmt = img.format
        img.verify()
    except Exception:
        return False
    finally:
        upload.seek(0)
    return fmt in ("JPEG", "PNG", "WEBP")


# A small file can still be a gigantic picture (a 10 MB PNG of one colour can be
# 30,000 x 30,000 pixels), which takes gigabytes of memory to shrink. 50 megapixels
# still allows photos from today's best phone cameras (48 MP).
MAX_PHOTO_PIXELS = 50_000_000
TOO_MANY_PIXELS_MESSAGE = gettext_lazy("That picture is too big (more than 50 megapixels). Please use a smaller photo.")


def photo_has_too_many_pixels(upload):
    """Reads only the picture's size from the file, not the picture itself."""
    from PIL import Image
    try:
        width, height = Image.open(upload).size
    except Exception:
        return False  # not a picture; valid_dish_photo refuses it
    finally:
        upload.seek(0)
    return width * height > MAX_PHOTO_PIXELS


@never_cache
@owner_required
def dish_photos(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    all_items = MenuItem.objects.filter(category__restaurant=restaurant)
    no_photo = Q(photo="") | Q(photo__isnull=True)
    total = all_items.count()
    missing = all_items.filter(no_photo).count()
    only_missing = request.GET.get("missing") == "1"
    items = all_items.filter(no_photo) if only_missing else all_items
    items = items.select_related("category").order_by("category__sort_order", "category__name", "name")
    return render(request, "ordering/dish_photos.html", {
        "restaurant": restaurant,
        "items": items,
        "total": total,
        "missing": missing,
        "only_missing": only_missing,
    })


@require_POST
@owner_required
def dish_photo_set(request, subdomain, pk):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    item = get_object_or_404(MenuItem, pk=pk, category__restaurant=restaurant)
    back = reverse("dish_photos", kwargs={"subdomain": subdomain})
    if request.POST.get("missing") == "1":
        back += "?missing=1"
    back += f"#item-{item.pk}"

    if request.POST.get("remove"):
        if item.photo:
            item.photo.delete(save=False)
            item.photo = None
            item.save()
        messages.success(request, _("Photo removed from %(name)s.") % {"name": item.name})
        return redirect(back)

    upload = request.FILES.get("photo")
    if not upload:
        messages.error(request, _("Please choose a photo."))
    elif upload.size > MAX_DISH_PHOTO:
        messages.error(request, _("That photo is larger than 10 MB."))
    elif not valid_dish_photo(upload):
        messages.error(request, _("We couldn't use that file. Please choose a JPG, PNG or WebP photo."))
    elif photo_has_too_many_pixels(upload):
        messages.error(request, TOO_MANY_PIXELS_MESSAGE)
    else:
        if item.photo:
            item.photo.delete(save=False)
        item.photo = upload
        item.save()
        messages.success(request, _("Photo saved for %(name)s.") % {"name": item.name})
    return redirect(back)

def day_label(day, today):
    full = date_format(day, "l, F j, Y")
    if day == today:
        return _("Today") + " · " + full
    if day == today - timedelta(days=1):
        return _("Yesterday") + " · " + full
    return full


def group_orders_by_day(orders):
    """orders: already sorted. Returns one group per local day, in the same order."""
    today = timezone.localdate()
    groups = []
    for order in orders:
        day = timezone.localtime(order.created_at).date()
        if not groups or groups[-1]["day"] != day:
            groups.append({
                "day": day, "label": day_label(day, today), "orders": [],
                "collected": 0, "collected_total": Decimal("0.00"), "cancelled": 0, "no_show": 0,
            })
        group = groups[-1]
        group["orders"].append(order)
        if order.status == "collected":
            group["collected"] += 1
            group["collected_total"] += order.total_price
        elif order.status == "cancelled":
            group["cancelled"] += 1
        elif order.status == "no_show":
            group["no_show"] += 1
    return groups


HISTORY_LIMIT = 500


@never_cache
@staff_required
def order_history(request, subdomain):
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    today = timezone.localdate()

    def parse_day(value, default):
        try:
            return date.fromisoformat(value)
        except (TypeError, ValueError):
            return default

    end = parse_day(request.GET.get("to"), today)
    start = parse_day(request.GET.get("from"), end - timedelta(days=6))
    if start > end:
        start, end = end, start
    status = request.GET.get("status", "")
    sort = "old" if request.GET.get("sort") == "old" else "new"

    tz = timezone.get_current_timezone()
    first = timezone.make_aware(datetime.combine(start, time.min), tz)
    last = timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min), tz)

    qs = Order.objects.filter(
        restaurant=restaurant, status__in=FINISHED_STATUSES,
        created_at__gte=first, created_at__lt=last,
    ).prefetch_related("items__menu_item", "items__options", "events")
    if status in FINISHED_STATUSES:
        qs = qs.filter(status=status)
    qs = qs.order_by("created_at" if sort == "old" else "-created_at")

    orders = list(qs[:HISTORY_LIMIT + 1])
    truncated = len(orders) > HISTORY_LIMIT
    orders = orders[:HISTORY_LIMIT]

    quick = [(_("Today"), today, today), (_("Last 7 days"), today - timedelta(days=6), today),
             (_("Last 30 days"), today - timedelta(days=29), today)]
    return render(request, "ordering/order_history.html", {
        "restaurant": restaurant,
        "groups": group_orders_by_day(orders),
        "start": start, "end": end, "status": status, "sort": sort,
        "truncated": truncated, "limit": HISTORY_LIMIT,
        "quick": [{"label": l, "url": f"?from={a.isoformat()}&to={b.isoformat()}"} for l, a, b in quick],
    })