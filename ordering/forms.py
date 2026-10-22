from django import forms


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