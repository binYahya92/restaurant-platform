from django.contrib import admin
from .models import Restaurant, MenuCategory, MenuItem, Order, OrderItem, StaffProfile
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin

class MenuItemInline(admin.TabularInline):
    model = MenuItem
    extra = 3


@admin.register(Restaurant)
class RestaurantAdmin(admin.ModelAdmin):
    list_display = ("name", "subdomain")
    prepopulated_fields = {"subdomain": ("name",)}


@admin.register(MenuCategory)
class MenuCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "restaurant", "sort_order")
    inlines = [MenuItemInline]


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ("unit_price", "quantity", "line_total")


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "customer_name", "restaurant", "status", "payment_status", "total_price", "created_at")
    list_filter = ("status", "payment_status", "restaurant")
    search_fields = ("customer_name", "phone_number")
    inlines = [OrderItemInline]


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = ("order", "menu_item", "quantity", "unit_price", "line_total")

class StaffProfileInline(admin.StackedInline):
    model = StaffProfile
    max_num = 1
    can_delete = True


User = get_user_model()
admin.site.unregister(User)


@admin.register(User)
class UserAdminWithRestaurant(UserAdmin):
    inlines = [StaffProfileInline]