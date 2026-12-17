from django.db import models


class DemoRequest(models.Model):
    """A restaurant that filled in the "Book a demo" form on the home page.

    You see these in the admin under Website > Demo requests. Tick "Contacted"
    once you have called them back, so you know who is still waiting.
    """
    name = models.CharField(max_length=100)
    restaurant_name = models.CharField(max_length=120)
    phone = models.CharField(max_length=30)
    message = models.TextField(blank=True, max_length=1000)
    language = models.CharField(max_length=5, default="en", help_text="The language of the page they used.")
    created_at = models.DateTimeField(auto_now_add=True)
    contacted = models.BooleanField(default=False, help_text="Tick once you have called them back.")
    notes = models.TextField(blank=True, help_text="Your own notes. Only you see these.")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.restaurant_name} ({self.name})"
