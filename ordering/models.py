from django.db import models
import os
from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image, ImageOps
from django.conf import settings
from datetime import time, timedelta

from django.utils import timezone
from django.utils.translation import get_language, gettext_lazy as _

SCHEDULE_WINDOW_MINUTES = 60
# A New order nobody has accepted or rejected after this long gets the louder, faster alarm and a red card.
ALERT_ESCALATE_MINUTES = 2
# An accepted order nobody marked "Ready" can be marked no-show this long after its pickup time.
# The gap keeps the button away from orders that are only running a little late.
NO_SHOW_AFTER_MINUTES = 15

# Longest text allowed in the free-text boxes. Without a limit, one form could send
# megabytes of text that every kitchen screen then downloads every 5 seconds.
MAX_DESCRIPTION_LENGTH = 1000  # dish descriptions (owner pages, admin, spreadsheet import)
MAX_NOTES_LENGTH = 500  # the customer's order notes at checkout

def shrink(field_file, max_side):
    """Resize a newly uploaded image so pages load fast on phones."""
    if not field_file or getattr(field_file, "_committed", True):
        return
    img = Image.open(field_file)
    img = ImageOps.exif_transpose(img)
    is_png = img.format == "PNG"
    img.thumbnail((max_side, max_side))
    if not is_png and img.mode != "RGB":
        img = img.convert("RGB")
    buf = BytesIO()
    if is_png:
        img.save(buf, format="PNG", optimize=True)
    else:
        img.save(buf, format="JPEG", quality=82, optimize=True)
    base = os.path.splitext(os.path.basename(field_file.name))[0]
    field_file.save(base + (".png" if is_png else ".jpg"), ContentFile(buf.getvalue()), save=False)

def in_customer_language(english, arabic):
    """The Arabic text when the page is in Arabic and the restaurant filled it in; otherwise the English text."""
    if arabic and get_language() == "ar":
        return arabic
    return english


class Restaurant(models.Model):
    name = models.CharField(max_length=100)
    subdomain = models.SlugField(unique=True)
    theme_color = models.CharField(max_length=7, default="#0e6b57")
    tax_rate = models.DecimalField(max_digits=6, decimal_places=3, default=0, help_text="Sales tax in percent, for example 6 for 6%")
    tagline = models.CharField(max_length=140, blank=True)
    tagline_ar = models.CharField("tagline (Arabic)", max_length=140, blank=True,
                                  help_text="Optional. Shown on the Arabic menu; if blank, the English tagline shows.")
    logo = models.ImageField(upload_to="logos/", blank=True)
    cover_image = models.ImageField(upload_to="covers/", blank=True)
    phone = models.CharField(max_length=30, blank=True, help_text="Shown to customers on the order status page, for example (313) 555-0123")

    ORDERING_CHOICES = [
        ("open", "Open"),
        ("paused", "Orders paused"),
        ("closed", "Closed"),
    ]
    ordering_status = models.CharField(max_length=10, choices=ORDERING_CHOICES, default="open")
    # When staff press Closed: the moment ordering opens again by itself (the start of the
    # next opening day), so an owner who forgets to press Open doesn't lose tomorrow's orders.
    # Empty for Open and Paused. Paused stays until someone presses Open.
    closed_until = models.DateTimeField(null=True, blank=True, editable=False)

    # The language a customer sees on their first visit. They can switch with the
    # English / العربية button, and their choice is remembered in a cookie.
    # Arabic is an add-on that only the site owner (a superuser) switches on, in the admin.
    # Off: customer pages are English only, with no language button, and owners don't
    # see the Arabic boxes. Arabic text already typed in is kept, just not shown.
    arabic_enabled = models.BooleanField(
        "Arabic enabled",
        default=False,
        help_text="Lets customers switch this restaurant's pages to Arabic. Only superusers can change this.",
    )
    default_language = models.CharField(
        max_length=5,
        choices=settings.LANGUAGES,
        default="en",
        help_text="The language customers see first. Only used when Arabic is enabled.",
    )

    # Opening hours, used for the pickup times customers can pick at checkout.
    # If closes_at is earlier than opens_at, the restaurant closes after midnight
    # (for example 5:00 PM to 2:00 AM). The same time for both means open 24 hours.
    opens_at = models.TimeField(default=time(11, 0), help_text="When the restaurant opens, for example 11:00")
    closes_at = models.TimeField(
        default=time(21, 0),
        help_text="When the restaurant closes, for example 21:00. "
        "Earlier than the opening time means after midnight (17:00 to 02:00).",
    )

    def __str__(self):
        return self.name

    @property
    def display_tagline(self):
        return in_customer_language(self.tagline, self.tagline_ar)

    def save(self, *args, **kwargs):
        shrink(self.logo, 400)
        shrink(self.cover_image, 1600)
        super().save(*args, **kwargs)


class DayHours(models.Model):
    """Opening hours for one day of the week. A day with no row uses the restaurant's
    opens_at / closes_at. Same rules: closing earlier than opening means after midnight,
    the same time for both means open 24 hours."""
    WEEKDAYS = [(0, _("Monday")), (1, _("Tuesday")), (2, _("Wednesday")), (3, _("Thursday")),
                (4, _("Friday")), (5, _("Saturday")), (6, _("Sunday"))]  # Python's date.weekday() numbers

    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="day_hours")
    weekday = models.PositiveSmallIntegerField(choices=WEEKDAYS)
    closed = models.BooleanField(default=False)
    opens_at = models.TimeField(null=True, blank=True)
    closes_at = models.TimeField(null=True, blank=True)

    class Meta:
        ordering = ["weekday"]
        constraints = [models.UniqueConstraint(fields=["restaurant", "weekday"], name="one_hours_row_per_weekday")]
        verbose_name_plural = "day hours"

    def __str__(self):
        return f"{self.restaurant}: {self.get_weekday_display()}"


class ClosedDate(models.Model):
    """A holiday or other one-off day the restaurant is closed. No pickup slots that day.
    For a late-night restaurant, this closes the business day that would open on this date."""
    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="closed_dates")
    date = models.DateField()
    note = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ["date"]
        constraints = [models.UniqueConstraint(fields=["restaurant", "date"], name="one_closed_row_per_date")]

    def __str__(self):
        return f"{self.restaurant}: closed {self.date}"


class MenuCategory(models.Model):
    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="categories")
    name = models.CharField(max_length=100)
    name_ar = models.CharField("name (Arabic)", max_length=100, blank=True,
                               help_text="Optional. If blank, the English name shows.")
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order"]
        verbose_name_plural = "menu categories"

    def __str__(self):
        return f"{self.restaurant.name}: {self.name}"

    @property
    def display_name(self):
        return in_customer_language(self.name, self.name_ar)


class MenuItem(models.Model):
    category = models.ForeignKey(MenuCategory, on_delete=models.CASCADE, related_name="items")
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, max_length=MAX_DESCRIPTION_LENGTH)
    name_ar = models.CharField("name (Arabic)", max_length=100, blank=True,
                               help_text="Optional. If blank, the English name shows.")
    description_ar = models.TextField("description (Arabic)", blank=True, max_length=MAX_DESCRIPTION_LENGTH,
                                      help_text="Optional. If blank, the English description shows.")
    price = models.DecimalField(max_digits=8, decimal_places=2)
    available = models.BooleanField(default=True)
    # Hidden by the owner: off the customer menu for good (until shown again), but kept so
    # old orders still point to it. "available" is the kitchen's day-to-day sold out switch.
    hidden = models.BooleanField(default=False)
    taxable = models.BooleanField(
        default=True, help_text="Untick for dishes that have no sales tax. Only owners and the platform operator can change it.")
    photo = models.ImageField(upload_to="items/", blank=True)


    def __str__(self):
        return self.name

    # Customer pages use these. The kitchen screen keeps using .name, so staff always see one name.
    @property
    def display_name(self):
        return in_customer_language(self.name, self.name_ar)

    @property
    def display_description(self):
        return in_customer_language(self.description, self.description_ar)

    @property
    def price_display(self):
        return f"${self.price:.2f}"
    
    def save(self, *args, **kwargs):
        shrink(self.photo, 800)
        super().save(*args, **kwargs)
    


# ---- Add-ons and options (for example "Spice level" or "Extras") ----
# A group belongs to one restaurant and can be attached to any of its dishes.
# A dish with no groups is ordered exactly as before.

MAX_GROUP_CHOICES = 20  # the most choices "pick up to" can allow


class OptionGroup(models.Model):
    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="option_groups")
    name = models.CharField(max_length=80, help_text='What customers are choosing, for example "Spice level" or "Extras".')
    name_ar = models.CharField("name (Arabic)", max_length=80, blank=True,
                               help_text="Optional. If blank, the English name shows.")
    # Required: the customer must pick at least one choice before adding the dish.
    # Optional: they can skip the group.
    required = models.BooleanField(default=False)
    # The most choices a customer can pick in this group. 1 = one choice only (round buttons).
    max_choices = models.PositiveSmallIntegerField(
        "pick up to", default=1, help_text="The most choices a customer can pick. 1 means one choice only.")
    # Customers see a dish's groups in this order (the same order on every dish).
    sort_order = models.PositiveIntegerField(default=0)
    items = models.ManyToManyField(MenuItem, related_name="option_groups", blank=True,
                                   help_text="The dishes that ask this question.")

    class Meta:
        ordering = ["sort_order", "pk"]

    def __str__(self):
        return self.name

    @property
    def display_name(self):
        return in_customer_language(self.name, self.name_ar)

    @property
    def single(self):
        """Only one choice allowed: shown as round buttons instead of tick boxes."""
        return self.max_choices <= 1

    @property
    def rule_label(self):
        """For staff pages: "Required, pick 1" or "Optional, up to 3"."""
        # In the staff member's language (see ordering/staff_language.py).
        if self.single:
            return str(_("Required, pick 1") if self.required else _("Optional, pick 1"))
        text = _("Required, up to %(n)s") if self.required else _("Optional, up to %(n)s")
        return str(text) % {"n": self.max_choices}


class OptionChoice(models.Model):
    group = models.ForeignKey(OptionGroup, on_delete=models.CASCADE, related_name="choices")
    name = models.CharField(max_length=80)
    name_ar = models.CharField("name (Arabic)", max_length=80, blank=True,
                               help_text="Optional. If blank, the English name shows.")
    # Added to the dish price for each dish ordered. 0 for a free choice like "Mild".
    price = models.DecimalField("extra price", max_digits=8, decimal_places=2, default=0)
    # The day-to-day sold out switch for one choice (the dish itself stays on the menu).
    available = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "pk"]

    def __str__(self):
        return f"{self.group.name}: {self.name}"

    @property
    def display_name(self):
        return in_customer_language(self.name, self.name_ar)

    @property
    def price_display(self):
        """ "+$1.50", or "" when the choice is free."""
        return f"+${self.price:.2f}" if self.price else ""


class Order(models.Model):
    # _() (gettext_lazy) shows these in Arabic on the kitchen screen for staff who chose Arabic.
    STATUS_CHOICES = [
        ("pending", _("Pending")),
        ("confirmed", _("Confirmed")),
        ("ready", _("Ready for pickup")),
        ("collected", _("Collected")),
        ("cancelled", _("Cancelled")),
        ("no_show", _("No-show")),
    ]
    PAYMENT_STATUS_CHOICES = [
        ("unpaid", _("Unpaid")),
        ("paid", _("Paid")),
    ]

    CANCELLED_BY_CUSTOMER = "Cancelled by the customer"

    @property
    def phone_link(self):
        """The number for a tap-to-call link, like "+13135550123" (US numbers, +1 added)."""
        digits = "".join(c for c in self.phone_number if c.isdigit())[-10:]
        return f"+1{digits}" if len(digits) == 10 else self.phone_number

    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="orders")
    customer_name = models.CharField(max_length=100)
    phone_number = models.CharField(max_length=20)
    pickup_time = models.DateTimeField(null=True, blank=True)
    # For "as soon as possible" orders: the clock time the kitchen promised when it accepted.
    # Empty for scheduled orders (they use pickup_time) and for orders not yet accepted.
    ready_at = models.DateTimeField(null=True, blank=True)
    # When staff changed the pickup time, the customer is asked to confirm it or cancel.
    # time_change_asked_at: when staff changed it (set again on every change).
    # time_change_confirmed_at: when the customer tapped Confirm. Empty = still waiting;
    # if they never answer, the order stays and the kitchen calls them.
    time_change_asked_at = models.DateTimeField(null=True, blank=True)
    time_change_confirmed_at = models.DateTimeField(null=True, blank=True)
    # When kitchen staff tapped "Noted" on a customer cancel, so it leaves the top of the orders page.
    cancel_noted_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default="unpaid")
    customer_notes = models.TextField(blank=True, max_length=MAX_NOTES_LENGTH)
    rejection_reason = models.CharField(max_length=200, blank=True)
    total_price = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    subtotal = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    tax_rate = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    tax_amount = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Order #{self.pk} for {self.customer_name}"

    @property
    def total_display(self):
        return f"${self.total_price:.2f}"

    @property
    def cancelled_by_customer(self):
        return self.status == "cancelled" and self.rejection_reason == self.CANCELLED_BY_CUSTOMER
    
    @property
    def waiting_for_time_confirm(self):
        """Staff changed the pickup time and the customer hasn't confirmed it yet."""
        return (
            self.status in ("pending", "confirmed")
            and self.time_change_asked_at is not None
            and self.time_change_confirmed_at is None
        )

    @property
    def is_future(self):
        """Scheduled for more than an hour from now, so it waits under 'Future orders'."""
        return (
            self.pickup_time is not None
            and self.pickup_time > timezone.now() + timedelta(minutes=SCHEDULE_WINDOW_MINUTES)
        )

    @property
    def waiting_too_long(self):
        """Still New (nobody accepted or rejected it) ALERT_ESCALATE_MINUTES after it was placed."""
        return (
            self.status == "pending"
            and self.created_at is not None
            and self.created_at <= timezone.now() - timedelta(minutes=ALERT_ESCALATE_MINUTES)
        )

    @property
    def is_running_late(self):
        """Accepted, promised time has passed, and the kitchen hasn't marked it ready yet."""
        return self.status == "confirmed" and self.ready_at is not None and self.ready_at < timezone.now()

    @property
    def can_be_no_show(self):
        """Ready orders any time; accepted ones only once their pickup time is well past.

        The second case is for a busy kitchen that never tapped "Ready for pickup". Without it,
        staff would have to reject the order, and it would be counted as cancelled.
        """
        if self.status == "ready":
            return True
        due = self.pickup_time or self.ready_at
        return (
            self.status == "confirmed"
            and due is not None
            and due <= timezone.now() - timedelta(minutes=NO_SHOW_AFTER_MINUTES)
        )

class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    menu_item = models.ForeignKey("MenuItem", on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=8, decimal_places=2)
    notes = models.CharField(max_length=200, blank=True)

    def __str__(self):
        return f"{self.quantity} x {self.menu_item.name}"

    @property
    def line_total(self):
        return self.unit_price * self.quantity

    @property
    def line_total_display(self):
        return f"${self.line_total:.2f}"

    @property
    def options_text(self):
        """ "Hot, Extra chutney" for the kitchen (English names)."""
        return ", ".join(o.name for o in self.options.all())

    @property
    def display_options_text(self):
        """The same for customer pages, in Arabic on Arabic pages."""
        return "، ".join(o.display_name for o in self.options.all()) if get_language() == "ar" else \
            ", ".join(o.display_name for o in self.options.all())

class OrderItemOption(models.Model):
    """A choice the customer picked for one order line, for example "Spice level: Hot".

    Names and the price are copied from the menu when the order is placed, so later
    menu edits (or deleting the option group) never change what an old order says.
    """
    order_item = models.ForeignKey(OrderItem, on_delete=models.CASCADE, related_name="options")
    group_name = models.CharField(max_length=80)
    name = models.CharField(max_length=80)
    name_ar = models.CharField(max_length=80, blank=True)
    price = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "pk"]

    def __str__(self):
        return f"{self.group_name}: {self.name}"

    @property
    def display_name(self):
        """For customer pages: the Arabic name on Arabic pages, when there is one."""
        return in_customer_language(self.name, self.name_ar)

    @property
    def price_display(self):
        return f"+${self.price:.2f}" if self.price else ""


class StaffProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="staff_profile")
    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="staff")

    # Owners manage the menu and settings on the staff pages; kitchen staff run orders and sold out.
    # Neither gets the Django admin: that needs "Staff status", which only the platform operator has.
    KITCHEN = "kitchen"
    OWNER = "owner"
    ROLE_CHOICES = [(KITCHEN, _("Kitchen staff")), (OWNER, _("Owner"))]
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default=KITCHEN, help_text='Owner: edits the menu and settings. Kitchen staff: orders and sold out only. Leave "Staff status" unticked for both; it opens this admin.')

    # "Log out all devices": raising this number ends every login of this person.
    # Each login remembers the number it started with (see ordering/staff_sessions.py).
    session_version = models.PositiveIntegerField(default=0, editable=False)

    # The language of the kitchen and owner pages for this person, set with the
    # English / العربية button on those pages (see ordering/staff_language.py).
    LANGUAGE_CHOICES = [("en", "English"), ("ar", "العربية")]
    language = models.CharField(max_length=5, choices=LANGUAGE_CHOICES, default="en", blank=True,
                                help_text="Language of the kitchen and owner pages for this person.")

    def __str__(self):
        return f"{self.user} at {self.restaurant} ({self.get_role_display()})"


class OrderEvent(models.Model):
    """One line of an order's history: who did what, and when.

    Saved for every staff action on an order (accept, reject, ready, collected,
    no-show, +10 min, new pickup time, noted) and for the customer's own cancel
    and time confirmation. `who` keeps the name as it was, so the line stays
    readable even if the account is later deleted.
    """
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    READY = "ready"
    COLLECTED = "collected"
    NO_SHOW = "no_show"
    DELAYED = "delayed"
    TIME_CHANGED = "time_changed"
    NOTED = "noted"
    CUSTOMER_CANCELLED = "customer_cancelled"
    CUSTOMER_CONFIRMED_TIME = "customer_confirmed_time"
    ACTION_CHOICES = [
        (ACCEPTED, _("Accepted")),
        (REJECTED, _("Rejected")),
        (READY, _("Marked ready")),
        (COLLECTED, _("Collected")),
        (NO_SHOW, _("Marked no-show")),
        (DELAYED, _("Added 10 min")),
        (TIME_CHANGED, _("Changed pickup time")),
        (NOTED, _("Noted the cancel")),
        (CUSTOMER_CANCELLED, _("Cancelled")),
        (CUSTOMER_CONFIRMED_TIME, _("Confirmed the new time")),
    ]

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="events")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    who = models.CharField(max_length=150)
    action = models.CharField(max_length=30, choices=ACTION_CHOICES)
    detail = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"Order #{self.order_id}: {self.get_action_display()} by {self.who}"

class MenuImport(models.Model):
    STATUS_CHOICES = [("draft", "Draft"), ("applied", "Applied")]

    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="imports")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    filename = models.CharField(max_length=200)
    rows = models.JSONField(default=list)
    # The Excel file's "Options" sheet (add-ons), one dict per choice. Empty for CSV files.
    option_rows = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="draft")
    summary = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.filename} ({self.status})"