import re

from django import forms
from django.utils.translation import gettext as _, gettext_lazy

from . import pickup_slots
from .models import (
    MAX_GROUP_CHOICES, MAX_NOTES_LENGTH, ClosedDate, DayHours, MenuCategory, MenuItem, OptionChoice, OptionGroup,
    Restaurant,
)


# ---- US phone numbers ----
# The site is US-only, so customers never type the country code: the page shows a
# fixed "+1" and they type the 10-digit number (area code + number).

US_PHONE_ATTRS = {
    "type": "tel",
    "inputmode": "tel",
    # "tel-national" asks the browser's autofill for the number without +1.
    "autocomplete": "tel-national",
    "placeholder": "313 555 0123",
    "dir": "ltr",  # keep digits left to right on Arabic pages
}


def clean_us_phone(value):
    """Turn what the customer typed into "(313) 555-0123", or raise ValidationError.

    Spaces, dashes, dots and brackets are fine. A leading 1 or +1 (from autofill or
    habit) is dropped. What is left must be exactly 10 digits, and the area code and
    the next three digits can't start with 0 or 1 (no real US number does).
    """
    digits = "".join(c for c in value if c.isdigit())
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] in "01" or digits[3] in "01":
        raise forms.ValidationError(_("Please enter a 10-digit US phone number, like 313 555 0123."))
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"


class CheckoutForm(forms.Form):
    customer_name = forms.CharField(
        max_length=100,
        label=gettext_lazy("Your name"),
        widget=forms.TextInput(attrs={"autocomplete": "name"}),
    )
    # US numbers only: the page shows a fixed +1 in front, the customer types 10 digits.
    phone_number = forms.CharField(
        max_length=20,
        label=gettext_lazy("Phone number"),
        widget=forms.TextInput(attrs=US_PHONE_ATTRS),
    )
    customer_notes = forms.CharField(
        required=False,
        max_length=MAX_NOTES_LENGTH,  # the browser also stops typing at this length
        label=gettext_lazy("Notes (optional)"),
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    # The chosen time, like "2026-12-08T18:30". The template draws the day and time
    # buttons itself, so this widget is never rendered.
    pickup_slot = forms.CharField(
        required=False,
        label=gettext_lazy("Pickup time"),
        widget=forms.HiddenInput,
    )

    def __init__(self, *args, restaurant, **kwargs):
        super().__init__(*args, **kwargs)
        self.restaurant = restaurant
        self.schedule_days = pickup_slots.schedule_days(restaurant)
        # False when paused, closed, after hours or in the last minutes before closing.
        self.asap_available = pickup_slots.asap_available(restaurant)

    def clean_pickup_slot(self):
        """Returns None for "as soon as possible", otherwise the pickup datetime.

        The page also sends pickup_mode: "asap" or "schedule" (the two big buttons).
        No pickup_mode (an older page, or a test) means: go by pickup_slot alone.

        When the restaurant is paused or closed, ASAP is refused here, on the server,
        even if the page still showed the ASAP button (it was loaded a minute before closing).
        """
        mode = self.data.get("pickup_mode")
        value = self.cleaned_data.get("pickup_slot")
        if mode == pickup_slots.ASAP:
            value = None  # the customer chose ASAP; ignore a time they tapped earlier
        elif mode == "schedule" and (not value or value == pickup_slots.ASAP):
            if self.asap_available:
                raise forms.ValidationError(_("Please pick a day and a time, or choose As soon as possible."))
            raise forms.ValidationError(_("Please pick a day and a time for your pickup."))
        pickup = pickup_slots.parse_pickup_choice(self.restaurant, value)
        if pickup is None and not self.asap_available:
            raise forms.ValidationError(
                _("As soon as possible isn't available right now. Please schedule a pickup for later.")
            )
        return pickup

    # Helpers for the template, so the page comes back the way the customer left it
    # when something else on the form (like the phone number) had an error.
    def chosen_slot(self):
        return self.data.get("pickup_slot", "") if self.is_bound else ""

    def chosen_mode(self):
        if not self.asap_available:
            return "schedule"  # the only choice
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
        return clean_us_phone(self.cleaned_data["phone_number"])


class FindOrderForm(forms.Form):
    phone_number = forms.CharField(
        max_length=20,
        label=gettext_lazy("Phone number used for the order"),
        widget=forms.TextInput(attrs=US_PHONE_ATTRS),
    )

    def clean_phone_number(self):
        return clean_us_phone(self.cleaned_data["phone_number"])


# ---- Owner: add or edit one dish (English only, like all staff pages) ----

MAX_DISH_PHOTO_BYTES = 10 * 1024 * 1024


class DishForm(forms.ModelForm):
    """The owner's add/edit dish form. Only this restaurant's categories can be chosen."""

    remove_photo = forms.BooleanField(required=False, label=gettext_lazy("Remove the current photo"))

    class Meta:
        model = MenuItem
        fields = ["name", "category", "price", "description", "name_ar", "description_ar", "available", "hidden",
                  "taxable", "photo"]
        labels = {
            "name": gettext_lazy("Name"),
            "price": gettext_lazy("Price"),
            "category": gettext_lazy("Category"),
            "description": gettext_lazy("Description"),
            "photo": gettext_lazy("Photo"),
            "taxable": gettext_lazy("Charge sales tax on this dish"),
            "hidden": gettext_lazy("Hide this dish from the menu"),
            "available": gettext_lazy("Available to order (untick to show it as sold out)"),
            "name_ar": gettext_lazy("Name in Arabic (optional)"),
            "description_ar": gettext_lazy("Description in Arabic (optional)"),
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "description_ar": forms.Textarea(attrs={"rows": 3, "dir": "rtl", "lang": "ar"}),
            "name_ar": forms.TextInput(attrs={"dir": "rtl", "lang": "ar"}),
            # A plain file box. The template shows the current photo and the remove tick box itself.
            "photo": forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        }

    def __init__(self, *args, restaurant, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)
        self.fields["category"].label_from_instance = lambda category: category.name
        self.fields["category"].queryset = restaurant.categories.order_by("sort_order", "name")
        self.fields["category"].empty_label = None
        self.fields["price"].widget.attrs.update({"inputmode": "decimal", "min": "0", "step": "0.01"})
        if not restaurant.arabic_enabled:
            # No Arabic boxes. Arabic text saved earlier is kept, because a field
            # that isn't on the form is never changed when the form is saved.
            del self.fields["name_ar"]
            del self.fields["description_ar"]
        # The option groups (Spice level, Extras...) this dish asks. Saved by the view after the dish.
        self.fields["option_groups"] = forms.ModelMultipleChoiceField(
            queryset=restaurant.option_groups.all(), required=False,
            widget=forms.CheckboxSelectMultiple, label=gettext_lazy("Options for this dish"),
            initial=list(self.instance.option_groups.all()) if self.instance.pk else [],
        )
        self.fields["option_groups"].label_from_instance = lambda group: f"{group.name} ({group.rule_label})"

    def clean_price(self):
        price = self.cleaned_data["price"]
        if price is not None and price < 0:
            raise forms.ValidationError(_("The price can't be below zero."))
        return price

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        # No new upload: keep whatever photo the dish already has.
        if not photo or photo == self.initial.get("photo"):
            return photo
        if photo.size > MAX_DISH_PHOTO_BYTES:
            raise forms.ValidationError(_("That photo is larger than 10 MB."))
        from .views import TOO_MANY_PIXELS_MESSAGE, photo_has_too_many_pixels, valid_dish_photo
        if not valid_dish_photo(photo):
            raise forms.ValidationError(_("We couldn't use that file. Please choose a JPG, PNG or WebP photo."))
        if photo_has_too_many_pixels(photo):
            raise forms.ValidationError(TOO_MANY_PIXELS_MESSAGE)
        return photo


class CategoryForm(forms.ModelForm):
    """The owner's add/rename category form. The order is changed with the up/down buttons instead."""

    class Meta:
        model = MenuCategory
        fields = ["name", "name_ar"]
        labels = {"name": gettext_lazy("Category name"), "name_ar": gettext_lazy("Name in Arabic (optional)")}
        widgets = {"name_ar": forms.TextInput(attrs={"dir": "rtl", "lang": "ar"})}

    def __init__(self, *args, restaurant, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)
        self.restaurant = restaurant
        if not restaurant.arabic_enabled:
            del self.fields["name_ar"]  # Arabic off: no Arabic box, saved Arabic is kept

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        same = self.restaurant.categories.filter(name__iexact=name)
        if self.instance.pk:
            same = same.exclude(pk=self.instance.pk)
        if same.exists():
            raise forms.ValidationError(_("You already have a category with this name."))
        return name


class OptionGroupForm(forms.ModelForm):
    """The owner's add/edit option group form (the group's own settings and its dishes).

    The choices inside the group are a separate set of rows (OptionChoiceFormSet).
    """

    items = forms.ModelMultipleChoiceField(
        queryset=MenuItem.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple, label=gettext_lazy("Dishes that ask this"),
    )

    class Meta:
        model = OptionGroup
        fields = ["name", "name_ar", "required", "max_choices", "items"]
        labels = {
            "name": gettext_lazy("Group name"),
            "name_ar": gettext_lazy("Group name in Arabic (optional)"),
            "required": gettext_lazy("Required: customers must choose before adding the dish"),
            "max_choices": gettext_lazy("Customers can pick up to"),
        }
        help_texts = {
            "name": gettext_lazy('What customers are choosing, for example "Spice level" or "Extras".'),
            "max_choices": gettext_lazy("1 means one choice only (for example Mild, Medium or Hot). "
                                        "More than 1 lets them tick several (for example extra toppings)."),
        }
        widgets = {
            "name_ar": forms.TextInput(attrs={"dir": "rtl", "lang": "ar"}),
            "max_choices": forms.NumberInput(attrs={"min": "1", "max": str(MAX_GROUP_CHOICES), "inputmode": "numeric"}),
        }

    def __init__(self, *args, restaurant, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)
        self.restaurant = restaurant
        self.fields["items"].queryset = MenuItem.objects.filter(category__restaurant=restaurant)
        self.fields["max_choices"].widget.attrs["min"] = "1"
        if not restaurant.arabic_enabled:
            del self.fields["name_ar"]  # Arabic off: no Arabic box, saved Arabic is kept

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        same = self.restaurant.option_groups.filter(name__iexact=name)
        if self.instance.pk:
            same = same.exclude(pk=self.instance.pk)
        if same.exists():
            raise forms.ValidationError(_("You already have an option group with this name."))
        return name

    def clean_max_choices(self):
        value = self.cleaned_data["max_choices"]
        if value is None or value < 1:
            raise forms.ValidationError(_("Must be at least 1."))
        if value > MAX_GROUP_CHOICES:
            raise forms.ValidationError(_("Can't be more than %(n)s.") % {"n": MAX_GROUP_CHOICES})
        return value


class OptionChoiceForm(forms.ModelForm):
    """One row of the choices table on the option group page."""

    class Meta:
        model = OptionChoice
        fields = ["name", "name_ar", "price", "available"]
        labels = {"name": gettext_lazy("Choice"), "name_ar": gettext_lazy("Arabic (optional)"), "price": gettext_lazy("Extra price"), "available": gettext_lazy("Available")}
        widgets = {
            "name_ar": forms.TextInput(attrs={"dir": "rtl", "lang": "ar"}),
            "price": forms.NumberInput(attrs={"inputmode": "decimal", "min": "0", "step": "0.01"}),
        }

    def __init__(self, *args, restaurant, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)
        if not restaurant.arabic_enabled:
            del self.fields["name_ar"]

        self.fields["price"].required = False  # blank means free

    def has_changed(self):
        # A new row with no choice name typed is an empty spare row, whatever its price or tick box say.
        if not self.instance.pk and not self.data.get(self.add_prefix("name"), "").strip():
            return False
        return super().has_changed()

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def clean_price(self):
        price = self.cleaned_data["price"]
        if price is None:
            return 0
        if price < 0:
            raise forms.ValidationError(_("The price can't be below zero."))
        return price


class BaseOptionChoiceFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        names = set()
        kept = 0
        for form in self.forms:
            if not form.has_changed() and not form.instance.pk:
                continue  # an empty spare row
            if self.can_delete and form.cleaned_data.get("DELETE"):
                continue
            name = form.cleaned_data.get("name", "")
            if name.lower() in names:
                form.add_error("name", _("This choice is already in the group."))
            names.add(name.lower())
            kept += 1
        if kept == 0:
            raise forms.ValidationError(_("Add at least one choice."))


OptionChoiceFormSet = forms.inlineformset_factory(
    OptionGroup, OptionChoice, form=OptionChoiceForm, formset=BaseOptionChoiceFormSet,
    fields=["name", "name_ar", "price", "available"], extra=3, can_delete=True,
    max_num=50, validate_max=True,
)


class RestaurantSettingsForm(forms.ModelForm):
    """The owner's settings: opening hours, tagline and the language customers see first."""

    class Meta:
        model = Restaurant
        fields = ["name", "phone", "theme_color", "logo", "cover_image",
                  "tagline", "tagline_ar", "default_language"]
        labels = {
            "name": gettext_lazy("Restaurant name"),
            "phone": gettext_lazy("Phone number"),
            "theme_color": gettext_lazy("Main colour"),
            "logo": gettext_lazy("Logo"),
            "cover_image": gettext_lazy("Cover photo"),
            "tagline": gettext_lazy("Tagline"),
            "tagline_ar": gettext_lazy("Tagline in Arabic (optional)"),
            "default_language": gettext_lazy("Language customers see first"),
        }
        help_texts = {
            "name": "",
            "phone": gettext_lazy("Shown to customers on their order page, so they can call you."),
            "theme_color": gettext_lazy("Used for buttons and headers on your pages."),
            "logo": "",
            "cover_image": "",
            "tagline": gettext_lazy("One short line under your name on the menu, for example Fresh Lebanese food since 1998."),
            "tagline_ar": gettext_lazy("Shown on the Arabic menu. If blank, the English tagline shows."),
            "default_language": gettext_lazy("Customers can still switch language on the menu page."),
        }
        widgets = {
            "tagline_ar": forms.TextInput(attrs={"dir": "rtl", "lang": "ar"}),
            "default_language": forms.RadioSelect,
            "phone": forms.TextInput(attrs={"type": "tel", "inputmode": "tel", "autocomplete": "tel"}),
            "theme_color": forms.TextInput(attrs={"type": "color"}),
            # Plain file boxes. The page shows the current picture and a remove tick box itself.
            "logo": forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
            "cover_image": forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        }

    remove_logo = forms.BooleanField(required=False, label=gettext_lazy("Remove the logo"))
    remove_cover_image = forms.BooleanField(required=False, label=gettext_lazy("Remove the cover photo"))

    def clean_theme_color(self):
        # The colour goes straight into the page's CSS, so only allow a real #rrggbb value.
        value = (self.cleaned_data.get("theme_color") or "").strip()
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise forms.ValidationError(_("Please pick a colour."))
        return value.lower()

    def _clean_picture(self, field):
        picture = self.cleaned_data.get(field)
        if not picture or picture == self.initial.get(field):
            return picture  # no new upload: keep the current picture
        if picture.size > MAX_DISH_PHOTO_BYTES:
            raise forms.ValidationError(_("That picture is larger than 10 MB."))
        from .views import TOO_MANY_PIXELS_MESSAGE, photo_has_too_many_pixels, valid_dish_photo
        if not valid_dish_photo(picture):
            raise forms.ValidationError(_("We couldn't use that file. Please choose a JPG, PNG or WebP picture."))
        if photo_has_too_many_pixels(picture):
            raise forms.ValidationError(TOO_MANY_PIXELS_MESSAGE)
        return picture

    def clean_logo(self):
        return self._clean_picture("logo")

    def clean_cover_image(self):
        return self._clean_picture("cover_image")

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)
        self.fields["default_language"].choices = [("en", gettext_lazy("English")), ("ar", gettext_lazy("Arabic (العربية)"))]
        if not self.instance.arabic_enabled:
            # English-only restaurant: no Arabic tagline and no language choice.
            # Their saved values are kept, because fields left off a form are never changed.
            del self.fields["tagline_ar"]
            del self.fields["default_language"]


class DayHoursForm(forms.Form):
    """One row of the weekly hours table on the Settings page (one per day of the week)."""
    closed = forms.BooleanField(required=False, label=gettext_lazy("Closed"))
    opens_at = forms.TimeField(required=False, label=gettext_lazy("Opens"),
                               widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"))
    closes_at = forms.TimeField(required=False, label=gettext_lazy("Closes"),
                                widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"))

    def __init__(self, *args, weekday, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, prefix=f"day{weekday}", **kwargs)
        self.weekday = weekday
        self.day_name = dict(DayHours.WEEKDAYS)[weekday]

    def clean(self):
        data = super().clean()
        if not data.get("closed"):
            if not data.get("opens_at") or not data.get("closes_at"):
                raise forms.ValidationError(_("Enter the opening and closing time, or tick Closed."))
        return data


class ClosedDateForm(forms.ModelForm):
    class Meta:
        model = ClosedDate
        fields = ["date", "note"]
        labels = {"date": gettext_lazy("Date"), "note": gettext_lazy("Reason (optional, only you see it)")}
        widgets = {"date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, restaurant, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)
        self.restaurant = restaurant

    def clean_date(self):
        from django.utils import timezone
        day = self.cleaned_data["date"]
        if day < timezone.localdate():
            raise forms.ValidationError(_("That date has already passed."))
        if self.restaurant.closed_dates.filter(date=day).exists():
            raise forms.ValidationError(_("That day is already in the list."))
        return day


# ---- Owner: Staff page (in the owner's language, see ordering/staff_language.py) ----

class StaffAddForm(forms.Form):
    """An owner adds a kitchen staff login. Usernames are shared by all restaurants, so they must be unique."""

    first_name = forms.CharField(max_length=150, label=gettext_lazy("First name"))
    last_name = forms.CharField(max_length=150, required=False, label=gettext_lazy("Last name (optional)"))
    username = forms.CharField(
        max_length=150, label=gettext_lazy("Username"),
        help_text=gettext_lazy("What they type to log in. Letters, numbers and . _ - only, for example sam.lee"),
        widget=forms.TextInput(attrs={"autocapitalize": "none", "autocomplete": "off", "spellcheck": "false"}),
    )
    password1 = forms.CharField(label=gettext_lazy("Password"), widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
                                strip=False, help_text=gettext_lazy("At least 8 characters, not too common, not only numbers."))
    password2 = forms.CharField(label=gettext_lazy("Type the password again"), strip=False,
                                widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    def clean_username(self):
        from django.contrib.auth import get_user_model
        value = self.cleaned_data["username"].strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]+", value):
            raise forms.ValidationError(_("Use only letters, numbers and . _ - (no spaces)."))
        if get_user_model().objects.filter(username__iexact=value).exists():
            raise forms.ValidationError(_("That username is taken. Please choose another, for example add a number."))
        return value

    def clean(self):
        from django.contrib.auth import get_user_model, password_validation
        data = super().clean()
        p1, p2 = data.get("password1"), data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", _("The two passwords are different."))
        elif p1:
            user = get_user_model()(username=data.get("username", ""), first_name=data.get("first_name", ""),
                                    last_name=data.get("last_name", ""))
            try:
                password_validation.validate_password(p1, user)
            except forms.ValidationError as e:
                self.add_error("password1", e)
        return data


class StaffPasswordForm(forms.Form):
    """An owner sets a new password for one of their kitchen staff (or themselves)."""

    password1 = forms.CharField(label=gettext_lazy("New password"), strip=False,
                                widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
                                help_text=gettext_lazy("At least 8 characters, not too common, not only numbers."))
    password2 = forms.CharField(label=gettext_lazy("Type it again"), strip=False,
                                widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        from django.contrib.auth import password_validation
        data = super().clean()
        p1, p2 = data.get("password1"), data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", _("The two passwords are different."))
        elif p1:
            try:
                password_validation.validate_password(p1, self.user)
            except forms.ValidationError as e:
                self.add_error("password1", e)
        return data
