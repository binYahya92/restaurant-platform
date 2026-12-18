"""Pickup times a customer can choose at checkout.

How it works, in plain words:
- Each day of the week can have its own hours, or be closed (DayHours). A day
  without its own hours uses the restaurant's usual opens_at / closes_at.
  One-off closed days, like holidays, are ClosedDate rows.
- A "business day" starts at that day's opening time. If the closing time is
  earlier than the opening time (for example 17:00 to 02:00), that day ends after
  midnight, on the next calendar day. The same time for both means open 24 hours.
- Slots are every 30 minutes, starting 30 minutes after opening time (the kitchen
  needs time to get going; OPENING_PREP_MINUTES). The last slot starts 30 minutes
  before closing, so the pickup window ends at closing time. When the day before
  is still open at this day's opening time (open 24 hours), there is no gap.
- A slot must be at least MIN_LEAD_MINUTES away (so the kitchen has time to cook)
  and at most DAYS_AHEAD days away.
- Paused and Closed (the kitchen's switch): no "as soon as possible", and no slots
  for the rest of the current opening day; later days can still be booked.
  Paused lasts until staff press Open. Closed ends by itself when the next opening
  day starts (Restaurant.closed_until).
- All times use the site time zone (TIME_ZONE in config/settings.py). Clock times
  that don't exist because of a daylight-saving jump (2:00 to 2:59 AM on the
  spring-forward night) are skipped.
"""
from datetime import UTC, datetime, timedelta

from django import forms
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.dates import WEEKDAYS_ABBR

ASAP = "asap"
SLOT_MINUTES = 30
DAYS_AHEAD = 7
MIN_LEAD_MINUTES = 30
OPENING_PREP_MINUTES = 30  # no pickup right at opening time: the first slot is this long after opening
LAST_ORDER_MINUTES = 15  # "as soon as possible" stops this long before closing
SLOT_FORMAT = "%Y-%m-%dT%H:%M"  # what the <option value="..."> holds, in local time

STEP = timedelta(minutes=SLOT_MINUTES)


def closes_after_midnight(restaurant):
    return restaurant.closes_at <= restaurant.opens_at


class Hours:
    """The opening hours of each business day from first_day to last_day, read from the database once.

    on(day) gives (opens_at, closes_at) for the business day that opens on `day`, or None if closed.
    """

    def __init__(self, restaurant, first_day, last_day):
        self.usual = (restaurant.opens_at, restaurant.closes_at)
        self.weekly = {}
        self.closed_dates = set()
        if restaurant.pk:
            for row in restaurant.day_hours.all():
                self.weekly[row.weekday] = None if row.closed else (row.opens_at, row.closes_at)
            if first_day is not None:  # None: only the weekly hours are needed
                self.closed_dates = set(
                    restaurant.closed_dates.filter(date__range=(first_day, last_day)).values_list("date", flat=True)
                )

    def for_weekday(self, weekday):
        return self.weekly.get(weekday, self.usual)

    def on(self, day):
        if day in self.closed_dates:
            return None
        return self.for_weekday(day.weekday())

    def same_every_day(self):
        return all(self.for_weekday(d) == self.usual for d in range(7))


def business_window(day, hours):
    """(start, end) as aware datetimes for a business day that opens on `day` with these hours."""
    opens, closes = hours
    start = timezone.make_aware(datetime.combine(day, opens))
    close_day = day + timedelta(days=1) if closes <= opens else day
    return start, timezone.make_aware(datetime.combine(close_day, closes))


def continues_from_day_before(hours, day, day_hours):
    """True if the business day before is still open when this one opens (open around the clock)."""
    before = hours.on(day - timedelta(days=1))
    if before is None:
        return False
    return business_window(day - timedelta(days=1), before)[1] >= business_window(day, day_hours)[0]


def slots_for_business_day(restaurant, day, hours=None, prep=None):
    """Every slot (as an aware datetime) for the business day that opens on `day`.

    hours: (opens_at, closes_at) for that day; looked up when not given. None = closed, no slots.
    prep: skip the first OPENING_PREP_MINUTES after opening; worked out when not given.
    """
    if hours is None or prep is None:
        week = Hours(restaurant, day - timedelta(days=1), day)
        if hours is None:
            hours = week.on(day)
            if hours is None:
                return []
        if prep is None:
            prep = not continues_from_day_before(week, day, hours)
    opens, closes = hours
    start = datetime.combine(day, opens)
    close_day = day + timedelta(days=1) if closes <= opens else day
    end = datetime.combine(close_day, closes)
    slots = []
    t = start + timedelta(minutes=OPENING_PREP_MINUTES) if prep else start
    while t + STEP <= end:
        aware = timezone.make_aware(t)
        # Skip clock times that don't exist (daylight saving spring-forward).
        # Going through UTC and back moves a missing time like 2:30 AM to 3:30 AM.
        if timezone.localtime(aware.astimezone(UTC)).replace(tzinfo=None) == t:
            slots.append(aware)
        t += STEP
    return slots


def available_slots(restaurant, now=None, staff=False):
    """Slots the customer may pick right now, grouped by day.

    Returns a list of (day, [aware datetimes]). Slots after midnight from last
    night's business day are put under today, so "Today" never shows twice.

    Paused or Closed: nothing before the next opening day (see switch_reopens_at).
    staff=True (the kitchen moving an order's time) ignores Paused and Closed.
    """
    now = now or timezone.now()
    earliest = now + timedelta(minutes=MIN_LEAD_MINUTES)
    if not staff:
        reopens = switch_reopens_at(restaurant, now)
        if reopens is not None:
            earliest = max(earliest, reopens)
    latest = now + timedelta(days=DAYS_AHEAD)
    today = timezone.localdate(now)

    hours = Hours(restaurant, today - timedelta(days=2), today + timedelta(days=DAYS_AHEAD))
    groups = {}
    seen = set()  # one day's late night can overlap the next day's early opening; list each time once
    # Start one day back: a late-night restaurant may still be open after midnight.
    for offset in range(-1, DAYS_AHEAD + 1):
        day = today + timedelta(days=offset)
        day_hours = hours.on(day)
        if day_hours is None:
            continue  # closed that day
        prep = not continues_from_day_before(hours, day, day_hours)
        for slot in slots_for_business_day(restaurant, day, day_hours, prep):
            if earliest <= slot <= latest and slot not in seen:
                seen.add(slot)
                groups.setdefault(max(day, today), []).append(slot)
    return [(day, sorted(slots)) for day, slots in sorted(groups.items())]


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


def schedule_days(restaurant, now=None, staff=False):
    """The same slots as available_slots, shaped for the day picker and time picker.

    Returns a list of dicts, one per day that has at least one slot:
      {"key": "2026-12-08", "tag": "Today" / "Tomorrow" / "", "weekday": "Tue",
       "date": "Dec 8", "full": "Tue, Dec 8",
       "slots": [{"value": "2026-12-08T18:30", "label": "6:30 PM"}, ...]}
    """
    now = now or timezone.now()
    today = timezone.localdate(now)
    days = []
    for day, slots in available_slots(restaurant, now, staff):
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


def parse_pickup_choice(restaurant, value, now=None, staff=False):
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
    allowed = {s for _day, slots in available_slots(restaurant, now, staff) for s in slots}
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
    now = now or timezone.now()
    today = timezone.localdate(now)
    hours = Hours(restaurant, today - timedelta(days=1), today + timedelta(days=1))
    last_orders = timedelta(minutes=LAST_ORDER_MINUTES)
    # Yesterday too: a late-night restaurant opened yesterday may still be open after midnight.
    for day in (today - timedelta(days=1), today):
        day_hours = hours.on(day)
        if day_hours is None:
            continue
        start, end = business_window(day, day_hours)
        if not (start <= now < end):
            continue
        if now < end - last_orders:
            return OPEN
        # Near closing. But if the next business day opens right as this one closes
        # (open 24 hours), there is no "last orders".
        next_hours = hours.on(day + timedelta(days=1))
        if next_hours is not None and business_window(day + timedelta(days=1), next_hours)[0] <= end:
            return OPEN
        return LAST_ORDERS
    return AFTER_HOURS


def current_business_day(hours, now):
    """The date the running opening day started on (yesterday for a late night after
    midnight). Outside opening hours: today's date."""
    today = timezone.localdate(now)
    for day in (today, today - timedelta(days=1)):
        day_hours = hours.on(day)
        if day_hours is not None:
            start, end = business_window(day, day_hours)
            if start <= now < end:
                return day
    return today


def next_opening(restaurant, now=None):
    """When the next opening day starts: the opening time of the first day after the
    current one that has hours. Used for Paused and Closed, so "the rest of today" is
    off but later days are not. Sets a far-off fallback when no day opens in the week ahead.
    """
    now = now or timezone.now()
    today = timezone.localdate(now)
    hours = Hours(restaurant, today - timedelta(days=1), today + timedelta(days=DAYS_AHEAD + 2))
    base = current_business_day(hours, now)
    for offset in range(1, DAYS_AHEAD + 2):
        day = base + timedelta(days=offset)
        day_hours = hours.on(day)
        if day_hours is not None:
            return business_window(day, day_hours)[0]
    return timezone.make_aware(datetime.combine(base + timedelta(days=1), datetime.min.time()))


def switch_status(restaurant, now=None):
    """The kitchen switch as it stands now: "open", "paused" or "closed".

    Closed turns back into Open by itself once closed_until has passed.
    (Closed with no closed_until, from before this rule, stays closed until someone presses Open.)
    """
    if restaurant.ordering_status == "closed" and restaurant.closed_until is not None:
        if (now or timezone.now()) >= restaurant.closed_until:
            return "open"
    return restaurant.ordering_status


def switch_reopens_at(restaurant, now=None):
    """None when the switch is Open. Otherwise the earliest pickup time customers may book."""
    now = now or timezone.now()
    status = switch_status(restaurant, now)
    if status == "closed" and restaurant.closed_until is not None:
        return restaurant.closed_until
    if status in ("paused", "closed"):
        return next_opening(restaurant, now)
    return None


def ordering_mode(restaurant, now=None):
    """The staff's Open/Paused/Closed switch wins; otherwise the opening hours decide."""
    status = switch_status(restaurant, now)
    if status == "paused":
        return PAUSED
    if status == "closed":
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
        return _("Online orders are paused right now. You can still schedule a pickup for another day.")
    if mode == CLOSED:
        return _("We're closed for the rest of today. You can still schedule a pickup for another day.")
    if mode == LAST_ORDERS:
        return _("We've stopped taking orders for right now (last orders are %(minutes)s minutes before closing). "
                 "You can still schedule a pickup for later. We'll review your order when we open.") % {
            "minutes": LAST_ORDER_MINUTES}
    return _("We're closed right now. You can still schedule a pickup for later. We'll review your order when we open.")


def _clock(t):
    return date_format(t, "g:i A")


def hours_label(restaurant, now=None):
    """For customers. "11:00 AM to 9:00 PM" or "Open 24 hours" when every day is the same;
    otherwise today's hours: "today 11:00 AM to 9:00 PM", "closed today"."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    hours = Hours(restaurant, today, today)
    if hours.same_every_day() and today not in hours.closed_dates:
        opens, closes = hours.usual
        if opens == closes:
            return _("Open 24 hours")
        return _("%(opens)s to %(closes)s") % {"opens": _clock(opens), "closes": _clock(closes)}
    day_hours = hours.on(today)
    if day_hours is None:
        return _("closed today")
    opens, closes = day_hours
    if opens == closes:
        return _("open 24 hours today")
    return _("today %(opens)s to %(closes)s") % {"opens": _clock(opens), "closes": _clock(closes)}


def hours_text(day_hours):
    """For staff pages, in the staff member's language: "11:00 AM to 9:00 PM", "Open 24 hours" or "Closed"."""
    if day_hours is None:
        return _("Closed")
    opens, closes = day_hours
    if opens == closes:
        return _("Open 24 hours")
    return _("%(opens)s to %(closes)s") % {"opens": _clock(opens), "closes": _clock(closes)}


def week_summary(restaurant):
    """For staff pages, in the staff member's language. Days with the same hours are joined:
    [("Mon to Fri", "11:00 AM to 9:00 PM"), ("Sat", "Closed"), ("Sun", "12:00 PM to 8:00 PM")]."""
    hours = Hours(restaurant, None, None)
    names = [str(WEEKDAYS_ABBR[d]) for d in range(7)]  # Django's own "Mon".."Sun", translated
    rows = []
    for d in range(7):
        text = hours_text(hours.for_weekday(d))
        if rows and rows[-1][2] == text:
            rows[-1][1] = d
        else:
            rows.append([d, d, text])
    if len(rows) == 1:
        return [(_("Every day"), rows[0][2])]
    return [(names[a] if a == b else _("%(first)s to %(last)s") % {"first": names[a], "last": names[b]}, text)
            for a, b, text in rows]
