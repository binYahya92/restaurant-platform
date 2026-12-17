from django.apps import AppConfig


class MarketingConfig(AppConfig):
    """The public website: the home page at / (and /ar/) with the "Book a demo" form."""
    default_auto_field = "django.db.models.BigAutoField"
    name = "marketing"
    verbose_name = "Website"
