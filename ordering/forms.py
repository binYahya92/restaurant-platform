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
    pickup_slot = forms.CharField(
        required=False,
        label="Pickup time",
        widget=forms.Select(),
    )

    def __init__(self, *args, restaurant, **kwargs):
        super().__init__(*args, **kwargs)
        self.restaurant = restaurant
        self.fields["pickup_slot"].widget.choices = pickup_slots.slot_choices(restaurant)

    def clean_pickup_slot(self):
        """Returns None for "as soon as possible", otherwise the pickup datetime."""
        return pickup_slots.parse_pickup_choice(self.restaurant, self.cleaned_data.get("pickup_slot"))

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