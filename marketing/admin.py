from django.contrib import admin

from .models import DemoRequest


@admin.register(DemoRequest)
class DemoRequestAdmin(admin.ModelAdmin):
    list_display = ("created_at", "restaurant_name", "name", "phone", "language", "contacted")
    list_filter = ("contacted", "language")
    list_editable = ("contacted",)
    search_fields = ("restaurant_name", "name", "phone")
    readonly_fields = ("name", "restaurant_name", "phone", "message", "language", "created_at")
    fields = ("created_at", "restaurant_name", "name", "phone", "language", "message", "contacted", "notes")

    def has_add_permission(self, request):
        return False  # requests only come from the website form
