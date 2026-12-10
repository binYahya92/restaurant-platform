"""Friendly pages for "not found" (404), "not allowed" (403) and "server error" (500).

Django shows these only when DEBUG = False (on the hosted site). With DEBUG = True
you get Django's yellow debug pages instead, which is what you want while building.

Each page offers a way back:
- customer addresses (/menu/<restaurant>/..., /ar/menu/...) link back to that menu,
  in the customer's language;
- kitchen and owner pages link to the staff home and offer Log out.
"""
import re

from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import get_language

from .models import Restaurant

CUSTOMER_PATH = re.compile(r"^/(?:ar/)?menu/(?P<sub>[-\w]+)/")
STAFF_PATH = re.compile(r"^/(?:menu/[-\w]+/orders/|staff/)")


def _back_link(request):
    """Where the page's "back" button should go, or None."""
    path = request.path_info
    if STAFF_PATH.match(path):
        return reverse("staff_home"), True
    match = CUSTOMER_PATH.match(path)
    if match:
        restaurant = Restaurant.objects.filter(subdomain=match["sub"]).first()
        if restaurant:
            return reverse("menu", kwargs={"subdomain": restaurant.subdomain}), False
    return None, False


def page_not_found(request, exception):
    back_url, staff = _back_link(request)
    return render(request, "404.html", {"back_url": back_url, "staff": staff}, status=404)


def permission_denied(request, exception):
    back_url, staff = _back_link(request)
    return render(request, "403.html", {"back_url": back_url, "staff": staff}, status=403)


def server_error(request):
    # Kept as plain as possible: something is already broken, so no database lookups.
    return render(request, "500.html", {"arabic": get_language() == "ar"}, status=500)
