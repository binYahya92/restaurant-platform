from django import forms
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin

from .models import MenuCategory, MenuItem, OptionChoice, OptionGroup, Restaurant, StaffProfile


def staff_restaurant_id(user):
    profile = getattr(user, "staff_profile", None)
    return profile.restaurant_id if profile else None


ARABIC_FIELDS = ("name_ar", "description_ar", "tagline_ar", "default_language")


def sees_arabic(request):
    """Superusers always see the Arabic boxes; an owner only if Arabic is on for their restaurant."""
    if request.user.is_superuser:
        return True
    return Restaurant.objects.filter(pk=staff_restaurant_id(request.user), arabic_enabled=True).exists()


def without_arabic(request, fields):
    return fields if sees_arabic(request) else tuple(f for f in fields if f not in ARABIC_FIELDS)


class OwnerScopedMixin:
    """Superusers see everything. Everyone else only sees their own restaurant's rows."""
    owner_lookup = "restaurant"

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        rid = staff_restaurant_id(request.user)
        if rid is None:
            return qs.none()
        return qs.filter(**{self.owner_lookup: rid})


# Arabic boxes type right-to-left, so the text looks right while it is being typed.
ARABIC_INPUT = {"dir": "rtl", "lang": "ar"}


class RestaurantAdminForm(forms.ModelForm):
    class Meta:
        model = Restaurant
        fields = "__all__"
        widgets = {
            "theme_color": forms.TextInput(attrs={"type": "color"}),
            "tagline_ar": forms.TextInput(attrs={**ARABIC_INPUT, "size": 60}),
        }


class MenuCategoryAdminForm(forms.ModelForm):
    class Meta:
        model = MenuCategory
        fields = "__all__"
        widgets = {"name_ar": forms.TextInput(attrs=ARABIC_INPUT)}


class MenuItemAdminForm(forms.ModelForm):
    class Meta:
        model = MenuItem
        fields = "__all__"
        widgets = {
            "name_ar": forms.TextInput(attrs=ARABIC_INPUT),
            "description_ar": forms.Textarea(attrs={**ARABIC_INPUT, "rows": 3}),
        }


@admin.register(Restaurant)
class RestaurantAdmin(OwnerScopedMixin, admin.ModelAdmin):
    owner_lookup = "pk"
    form = RestaurantAdminForm
    list_display = ("name", "subdomain", "ordering_status")
    # Opening hours aren't here: owners set them per day (and closed days) on their Settings page.
    fields = ("name", "tagline", "tagline_ar", "logo", "cover_image", "theme_color", "tax_rate", "ordering_status",
              "arabic_enabled", "default_language", "subdomain")

    def get_fields(self, request, obj=None):
        return without_arabic(request, self.fields)

    def get_readonly_fields(self, request, obj=None):
        # Owners can see these but only a superuser can change them.
        # (Owners choose the first language themselves, but only once Arabic is on.)
        return () if request.user.is_superuser else ("subdomain", "tax_rate", "arabic_enabled")

    def get_prepopulated_fields(self, request, obj=None):
        return {"subdomain": ("name",)} if request.user.is_superuser else {}

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


class MenuItemInline(admin.TabularInline):
    model = MenuItem
    form = MenuItemAdminForm
    extra = 2
    fields = ("name", "name_ar", "description", "description_ar", "price", "photo", "available", "taxable")

    def get_fields(self, request, obj=None):
        return without_arabic(request, self.fields)


@admin.register(MenuCategory)
class MenuCategoryAdmin(OwnerScopedMixin, admin.ModelAdmin):
    form = MenuCategoryAdminForm
    list_display = ("name", "restaurant", "sort_order")
    inlines = [MenuItemInline]

    def get_exclude(self, request, obj=None):
        if request.user.is_superuser:
            return None
        return ("restaurant",) if sees_arabic(request) else ("restaurant", "name_ar")

    def save_model(self, request, obj, form, change):
        if not request.user.is_superuser:
            obj.restaurant_id = staff_restaurant_id(request.user)
        super().save_model(request, obj, form, change)


@admin.register(MenuItem)
class MenuItemAdmin(OwnerScopedMixin, admin.ModelAdmin):
    owner_lookup = "category__restaurant"
    form = MenuItemAdminForm
    list_display = ("name", "name_ar", "category", "price", "available", "taxable")
    fields = ("category", "name", "name_ar", "description", "description_ar", "price", "photo", "available", "taxable")
    list_display_links = ("name",)
    list_editable = ("available", "taxable")
    search_fields = ("name", "name_ar")

    def get_fields(self, request, obj=None):
        return without_arabic(request, self.fields)

    def get_list_display(self, request):
        return without_arabic(request, self.list_display)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "category" and not request.user.is_superuser:
            kwargs["queryset"] = MenuCategory.objects.filter(
                restaurant_id=staff_restaurant_id(request.user)
            )
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


class OptionGroupAdminForm(forms.ModelForm):
    class Meta:
        model = OptionGroup
        fields = "__all__"
        widgets = {"name_ar": forms.TextInput(attrs=ARABIC_INPUT)}

    def clean(self):
        cleaned = super().clean()
        restaurant = cleaned.get("restaurant")
        items = cleaned.get("items")
        if restaurant and items:
            other = [i.name for i in items if i.category.restaurant_id != restaurant.pk]
            if other:
                self.add_error("items", "These dishes belong to another restaurant: " + ", ".join(other))
        return cleaned


class OptionChoiceInline(admin.TabularInline):
    model = OptionChoice
    extra = 3
    fields = ("name", "name_ar", "price", "available", "sort_order")

    def get_fields(self, request, obj=None):
        return without_arabic(request, self.fields)


@admin.register(OptionGroup)
class OptionGroupAdmin(OwnerScopedMixin, admin.ModelAdmin):
    """Add-ons and options. Owners use their own Options page; this is for the platform operator."""
    form = OptionGroupAdminForm
    list_display = ("name", "restaurant", "required", "max_choices", "sort_order")
    list_filter = ("restaurant",)
    search_fields = ("name", "name_ar")
    filter_horizontal = ("items",)
    inlines = [OptionChoiceInline]


class StaffProfileInline(admin.StackedInline):
    model = StaffProfile
    max_num = 1
    can_delete = True
    verbose_name = "restaurant and role"
    verbose_name_plural = "Restaurant and role (needed to log in to the staff pages)"

    def get_min_num(self, request, obj=None, **kwargs):
        # A new user made here is always restaurant staff, so the restaurant must be filled in.
        # Without it they can log in but have no orders to see. (Existing users may have none,
        # for example a superuser.)
        return 1 if obj is None else 0


User = get_user_model()
admin.site.unregister(User)


@admin.register(User)
class UserAdminWithRestaurant(UserAdmin):
    inlines = [StaffProfileInline]