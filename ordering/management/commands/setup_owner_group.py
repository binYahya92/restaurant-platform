from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand

OWNER_PERMISSIONS = [
    "view_restaurant", "change_restaurant",
    "view_menucategory", "add_menucategory", "change_menucategory", "delete_menucategory",
    "view_menuitem", "add_menuitem", "change_menuitem", "delete_menuitem",
]


class Command(BaseCommand):
    help = "Create or update the 'Restaurant owner' permission group"

    def handle(self, *args, **options):
        group, _ = Group.objects.get_or_create(name="Restaurant owner")
        perms = Permission.objects.filter(
            content_type__app_label="ordering", codename__in=OWNER_PERMISSIONS
        )
        group.permissions.set(perms)
        self.stdout.write(f"'Restaurant owner' group has {group.permissions.count()} permissions")