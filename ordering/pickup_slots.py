"""Pickup times a customer can choose at checkout.

How it works, in plain words:
- A "business day" starts at the restaurant's opening time. If the closing time is
  earlier than the opening time (for example 17:00 to 02:00), that day ends after
  midnight, on the next calendar day. The same time for both means open 24 hours.
- Slots are every 30 minutes, starting at opening time. The last slot starts
  30 minutes before closing, so the pickup window ends at closing time.
- A slot must be at least MIN_LEAD_MINUTES away (so the kitchen has time to cook)
  and at most DAYS_AHEAD days away.
- All times use the site time zone (TIME_ZONE in config/settings.py). Clock times
  that don't exist because of a daylight-saving jump (2:00 to 2:59 AM on the
  spring-forward night) are skipped.
"""
from datetime import UTC, datetime, timedelta

from django import forms
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

ASAP = "asap"
SLOT_MINUTES = 30
DAYS_AHEAD = 7
MIN_LEAD_MINUTES = 30
LAST_ORDER_MINUTES = 15  # "as soon as possible" stops this long before closing
SLOT_FORMAT = "%Y-%m-%dT%H:%M"  # what the <option value="..."> holds, in local time

STEP = timedelta(minutes=SLOT_MINUTES)


def closes_after_midnight(restaurant):
    return restaurant.closes_at <= restaurant.opens_at


def slots_for_business_day(restaurant, day):
    """Every slot (as an aware datetime) for the business day that opens on `day`."""
    start = datetime.combine(day, restaurant.opens_at)
    close_day = day + timedelta(days=1) if closes_after_midnight(restaurant) else day
    end = datetime.combine(close_day, restaurant.closes_at)
    slots = []
    t = start
    while t + STEP <= end:
        aware = timezone.make_aware(t)
        # Skip clock times that don't exist (daylight saving spring-forward).
        # Going through UTC and back moves a missing time like 2:30 AM to 3:30 AM.
        if timezone.localtime(aware.astimezone(UTC)).replace(tzinfo=None) == t:
            slots.append(aware)
        t += STEP
    return slots


def available_slots(restaurant, now=None):
    """Slots the customer may pick right now, grouped by day.

    Returns a list of (day, [aware datetimes]). Slots after midnight from last
    night's business day are put under today, so "Today" never shows twice.
    """
    now = now or timezone.now()
    earliest = now + timedelta(minutes=MIN_LEAD_MINUTES)
    latest = now + timedelta(days=DAYS_AHEAD)
    today = timezone.localdate(now)

    groups = {}
    # Start one day back: a late-night restaurant may still be open after midnight.
    for offset in range(-1, DAYS_AHEAD + 1):
        day = today + timedelta(days=offset)
        for slot in slots_for_business_day(restaurant, day):
            if earliest <= slot <= latest:
                groups.setdefault(max(day, today), []).append(slot)
    return sorted(groups.items())


def day_label(day, today):
    if day == today:
        return _("Today")
    if day == today + timedelta(days=1):
        return _("Tomorrow")
    return date_format(day, "l, M j")


def slot_label(slot, group_day):
    """6:30 PM, or 1:00 AM (Sat) when the slot is after midnight."""
    local = timezone.localtime(slot)
    label = date_format(local, "g:i A")
    if local.date() != group_day:
        label += " (" + date_format(local, "D") + ")"
    return label


def slot_value(slot):
    return timezone.localtime(slot).strftime(SLOT_FORMAT)


def slot_choices(restaurant, now=None):
    """Choices for a <select>: "As soon as possible" first, then one group per day."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    choices = [(ASAP, _("As soon as possible"))]
    for day, slots in available_slots(restaurant, now):
        choices.append((day_label(day, today), [(slot_value(s), slot_label(s, day)) for s in slots]))
    return choices


def schedule_days(restaurant, now=None):
    """The same slots as available_slots, shaped for the day picker and time picker.

    Returns a list of dicts, one per day that has at least one slot:
      {"key": "2026-12-08", "tag": "Today" / "Tomorrow" / "", "weekday": "Tue",
       "date": "Dec 8", "full": "Tue, Dec 8",
       "slots": [{"value": "2026-12-08T18:30", "label": "6:30 PM"}, ...]}
    """
    now = now or timezone.now()
    today = timezone.localdate(now)
    days = []
    for day, slots in available_slots(restaurant, now):
        tag = day_label(day, today) if day <= today + timedelta(days=1) else ""
        days.append({
            "key": day.isoformat(),
            "tag": tag,
            "weekday": date_format(day, "D"),
            "date": date_format(day, "M j"),
            "full": date_format(day, "D, M j"),
            "slots": [{"value": slot_value(s), "label": slot_label(s, day)} for s in slots],
        })
    return days


def parse_pickup_choice(restaurant, value, now=None):
    """Check what the customer sent. Returns None for ASAP, or the pickup datetime.

    Raises forms.ValidationError with a message the customer can understand.
    Never trust the drop-down: someone can send any value they like.
    """
    if not value or value == ASAP:
        return None
    now = now or timezone.now()
    try:
        naive = datetime.strptime(value, SLOT_FORMAT)
    except (TypeError, ValueError):
        raise forms.ValidationError(_("Please pick a pickup time from the list."))
    pickup = timezone.make_aware(naive)

    if pickup < now + timedelta(minutes=MIN_LEAD_MINUTES):
        raise forms.ValidationError(_("That pickup time is too soon or has passed. Please pick a later time."))
    if pickup > now + timedelta(days=DAYS_AHEAD):
        raise forms.ValidationError(_("You can schedule a pickup up to %(days)s days ahead.") % {"days": DAYS_AHEAD})
    allowed = {s for _day, slots in available_slots(restaurant, now) for s in slots}
    if pickup not in allowed:
        raise forms.ValidationError(_("The restaurant is closed at that time. Please pick another time."))
    return pickup


# ---------------------------------------------------------------------------
# Can the customer order "as soon as possible" right now?
#
# Worked out fresh on every page load from the clock and the opening hours, so
# nothing has to run in the background to "close" the restaurant at night.
# ---------------------------------------------------------------------------

# What ordering_mode() returns:
OPEN = "open"                # ASAP and scheduled orders
PAUSED = "paused"            # staff pressed Paused: scheduled orders only
CLOSED = "closed"            # staff pressed Closed: scheduled orders only
LAST_ORDERS = "last_orders"  # open, but less than LAST_ORDER_MINUTES before closing: scheduled only
AFTER_HOURS = "after_hours"  # outside opening hours: scheduled only


def hours_status(restaurant, now=None):
    """OPEN, LAST_ORDERS or AFTER_HOURS, from the opening hours alone."""
    if restaurant.opens_at == restaurant.closes_at:
        return OPEN  # open 24 hours
    now = now or timezone.now()
    today = timezone.localdate(now)
    last_orders = timedelta(minutes=LAST_ORDER_MINUTES)
    # Yesterday too: a late-night restaurant opened yesterday may still be open after midnight.
    for day in (today - timedelta(days=1), today):
        start = timezone.make_aware(datetime.combine(day, restaurant.opens_at))
        close_day = day + timedelta(days=1) if closes_after_midnight(restaurant) else day
        end = timezone.make_aware(datetime.combine(close_day, restaurant.closes_at))
        if start <= now < end - last_orders:
            return OPEN
        if end - last_orders <= now < end:
            return LAST_ORDERS
    return AFTER_HOURS


def ordering_mode(restaurant, now=None):
    """The staff's Open/Paused/Closed switch wins; otherwise the opening hours decide."""
    if restaurant.ordering_status == "paused":
        return PAUSED
    if restaurant.ordering_status == "closed":
        return CLOSED
    return hours_status(restaurant, now)


def asap_available(restaurant, now=None):
    return ordering_mode(restaurant, now) == OPEN


def can_take_orders(restaurant, now=None):
    """True if the customer can order in some way: ASAP now, or at least one slot to schedule."""
    return asap_available(restaurant, now) or bool(available_slots(restaurant, now))


def ordering_notice(restaurant, now=None):
    """The yellow note customers see when ASAP isn't available. Empty string when open."""
    mode = ordering_mode(restaurant, now)
    if mode == OPEN:
        return ""
    if not available_slots(restaurant, now):
        return _("We aren't taking orders right now. Please check back later.")
    if mode == PAUSED:
        return _("Online orders are paused for a little while. You can still schedule a pickup for later. "
                 "The restaurant will review your order when they're back.")
    if mode == LAST_ORDERS:
        return _("We've stopped taking orders for right now (last orders are %(minutes)s minutes before closing). "
                 "You can still schedule a pickup for later. We'll review your order when we open.") % {
            "minutes": LAST_ORDER_MINUTES}
    return _("We're closed right now. You can still schedule a pickup for later. We'll review your order when we open.")


def hours_label(restaurant):
    """ "11:00 AM to 9:00 PM", or "Open 24 hours"."""
    if restaurant.opens_at == restaurant.closes_at:
        return _("Open 24 hours")
    fmt = lambda t: date_format(t, "g:i A")
    return _("%(opens)s to %(closes)s") % {"opens": fmt(restaurant.opens_at), "closes": fmt(restaurant.closes_at)}
