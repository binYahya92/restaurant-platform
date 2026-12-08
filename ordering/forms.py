from django import forms

from . import pickup_slots


class CheckoutForm(forms.Form):
    customer_name = forms.CharField(
        max_length=100,
        label="Your name",
        widget=forms.TextInput(attrs={"autocomplete": "name"}),
    )
    phone_number = forms.CharField(
        max_length=20,
        label="Phone number",
        widget=forms.TextInput(attrs={"type": "tel", "inputmode": "tel", "autocomplete": "tel"}),
    )
    customer_notes = forms.CharField(
        required=False,
        label="Notes (optional)",
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    # The chosen time, like "2026-12-08T18:30". The template draws the day and time
    # buttons itself, so this widget is never rendered.
    pickup_slot = forms.CharField(
        required=False,
        label="Pickup time",
        widget=forms.HiddenInput,
    )

    def __init__(self, *args, restaurant, **kwargs):
        super().__init__(*args, **kwargs)
        self.restaurant = restaurant
        self.schedule_days = pickup_slots.schedule_days(restaurant)

    def clean_pickup_slot(self):
        """Returns None for "as soon as possible", otherwise the pickup datetime.

        The page also sends pickup_mode: "asap" or "schedule" (the two big buttons).
        No pickup_mode (an older page, or a test) means: go by pickup_slot alone.
        """
        if self.data.get("pickup_mode") == pickup_slots.ASAP:
            return None  # the customer chose ASAP; ignore a time they tapped earlier
        value = self.cleaned_data.get("pickup_slot")
        if self.data.get("pickup_mode") == "schedule" and (not value or value == pickup_slots.ASAP):
            raise forms.ValidationError("Please pick a day and a time, or choose As soon as possible.")
        return pickup_slots.parse_pickup_choice(self.restaurant, value)

    # Helpers for the template, so the page comes back the way the customer left it
    # when something else on the form (like the phone number) had an error.
    def chosen_slot(self):
        return self.data.get("pickup_slot", "") if self.is_bound else ""

    def chosen_mode(self):
        if not self.is_bound:
            return pickup_slots.ASAP
        mode = self.data.get("pickup_mode")
        if mode in (pickup_slots.ASAP, "schedule"):
            return mode
        slot = self.chosen_slot()
        return "schedule" if slot and slot != pickup_slots.ASAP else pickup_slots.ASAP

    def chosen_day(self):
        """The day whose times are shown first: the day of the chosen time, else the first day."""
        slot = self.chosen_slot()
        for day in self.schedule_days:
            if any(s["value"] == slot for s in day["slots"]):
                return day["key"]
        return self.schedule_days[0]["key"] if self.schedule_days else ""

    def clean_phone_number(self):
        value = self.cleaned_data["phone_number"]
        digits = "".join(c for c in value if c.isdigit())
        if len(digits) < 7:
            raise forms.ValidationError("Please enter a valid phone number.")
        return value
    
class FindOrderForm(forms.Form):
    phone_number = forms.CharField(
        max_length=20,
        label="Phone number used for the order",
        widget=forms.TextInput(attrs={"type": "tel", "inputmode": "tel", "autocomplete": "tel"}),
    )

    def clean_phone_number(self):
        value = self.cleaned_data["phone_number"]
        digits = "".join(c for c in value if c.isdigit())
        if len(digits) < 7:
            raise forms.ValidationError("Please enter the full phone number.")
        return value