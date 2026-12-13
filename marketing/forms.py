from django import forms
from django.utils.translation import gettext_lazy

from ordering.forms import US_PHONE_ATTRS, clean_us_phone

from .models import DemoRequest


class DemoRequestForm(forms.ModelForm):
    # A hidden trap field. People never see it, so they leave it empty; simple spam
    # robots fill in every box. If it has anything in it, we quietly ignore the form.
    website = forms.CharField(required=False, widget=forms.TextInput(
        attrs={"tabindex": "-1", "autocomplete": "off"}))

    class Meta:
        model = DemoRequest
        fields = ["name", "restaurant_name", "phone", "message"]
        labels = {
            "name": gettext_lazy("Your name"),
            "restaurant_name": gettext_lazy("Restaurant name"),
            "phone": gettext_lazy("Phone number"),
            "message": gettext_lazy("Anything you'd like us to know? (optional)"),
        }
        widgets = {
            "name": forms.TextInput(attrs={"autocomplete": "name"}),
            "restaurant_name": forms.TextInput(attrs={"autocomplete": "organization"}),
            "phone": forms.TextInput(attrs=US_PHONE_ATTRS),
            "message": forms.Textarea(attrs={"rows": 3, "maxlength": 1000}),
        }

    def clean_phone(self):
        return clean_us_phone(self.cleaned_data["phone"])

    def is_spam(self):
        return bool(self.cleaned_data.get("website"))
