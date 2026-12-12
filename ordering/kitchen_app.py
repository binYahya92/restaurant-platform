"""Lets a restaurant install its kitchen screen like an app (a "progressive web app").

Two small pieces make a browser offer "Install app" / "Add to Home Screen":

1. The manifest (manifest view below): a short JSON file that tells the browser the
   app's name, colour and icons, and which page to open from the home screen icon.
   Each restaurant gets its own, so the icon is labelled with the restaurant's name
   and the title bar uses the restaurant's colour.

2. The service worker (service_worker view below): a tiny script the browser keeps
   running for the kitchen pages. Ours does one thing only: if the tablet loses its
   connection while opening a kitchen page, it shows a "No connection, retrying" page
   instead of the browser's error page, and reloads when the connection is back.
   It never stores (caches) orders, so the screen always shows live orders.

The installed app is the same Django website: no Android or iOS app to build or update.
"""
from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import Restaurant


@require_GET
def manifest(request, subdomain):
    """The kitchen app's manifest for one restaurant.

    No login needed: browsers fetch the manifest without the staff login cookie,
    and it only holds things already shown on the public menu (name and colour).
    The page it opens (start_url) still asks for a staff login as usual.
    """
    restaurant = get_object_or_404(Restaurant, subdomain=subdomain)
    start_url = reverse("restaurant_orders", kwargs={"subdomain": restaurant.subdomain})
    data = {
        # "id" tells the browser which app this is, so each restaurant's kitchen app is its own app.
        "id": start_url,
        "name": f"{restaurant.name} Kitchen",
        # Shown under the home screen icon, where space is short.
        "short_name": restaurant.name[:12],
        "description": f"Kitchen orders screen for {restaurant.name}, by {settings.APP_BRAND_NAME}.",
        "start_url": start_url,
        # The whole site, so the login page and Manage pages also open inside the app window.
        "scope": "/",
        # Full screen without the browser's address bar.
        "display": "standalone",
        "theme_color": restaurant.theme_color,
        "background_color": "#fafafa",
        "icons": [
            {"src": static("ordering/app/icon-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": static("ordering/app/icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": static("ordering/app/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png",
             "purpose": "maskable"},
        ],
    }
    response = JsonResponse(data, content_type="application/manifest+json")
    # Let browsers keep it for an hour; a changed name or colour shows up after that.
    response["Cache-Control"] = "public, max-age=3600"
    return response


@never_cache
@require_GET
def service_worker(request):
    """The service worker script. It is served from the site root (/kitchen-sw.js),
    not from /static/, because a service worker may only look after pages at or
    below its own address. The kitchen page registers it for that restaurant's
    kitchen pages only (/menu/<restaurant>/orders/...), not for customer pages.
    never_cache makes browsers check for a new version every time."""
    return render(request, "ordering/kitchen-sw.js", content_type="text/javascript; charset=utf-8")
