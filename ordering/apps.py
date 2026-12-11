from django.apps import AppConfig


class OrderingConfig(AppConfig):
    name = 'ordering'

    def ready(self):
        # Connects the login signal for "Log out all devices" (ordering/staff_sessions.py).
        from . import staff_sessions  # noqa: F401
