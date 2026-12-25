from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse, translate_url
from django.utils import translation
from django.utils.translation import gettext as _

from ordering.client_ip import client_ip
from ordering.language import SUPPORTED

from .forms import DemoRequestForm
from .models import DemoRequest

# Limit against form floods (robots or pranks). A real restaurant sends one request;
# this allows a few typos and retries from the same internet address.
MAX_DEMO_REQUESTS_PER_ADDRESS = 5
DEMO_REQUEST_MINUTES = 60

DEMO_MENU = "momo"  # the demo restaurant the "Try the demo menu" button opens


def _address_key(request):
    return f"demo-requests-from:{client_ip(request)}"


def _too_many(request):
    return cache.get(_address_key(request), 0) >= MAX_DEMO_REQUESTS_PER_ADDRESS


def _count_request(request):
    key = _address_key(request)
    cache.add(key, 0, DEMO_REQUEST_MINUTES * 60)
    try:
        cache.incr(key)
    except ValueError:  # it expired a moment ago
        cache.set(key, 1, DEMO_REQUEST_MINUTES * 60)


def _already_requested(phone):
    """True if this phone number has asked for a demo before.

    The form saves every number in one format, "(313) 555-0123", so it doesn't matter
    how it was typed. Deleting the request in the admin lets the number ask again.
    """
    if DemoRequest.objects.filter(phone=phone).exists():
        return True
    # A double click sends the form twice at the same moment, before the first one is
    # saved. cache.add() only succeeds for the first, so the second counts as a repeat.
    digits = "".join(c for c in phone if c.isdigit())
    return not cache.add(f"demo-request-saving:{digits}", 1, 10)


def home(request):
    """The public home page, in English at / and Arabic at /ar/.

    Visitors who picked Arabic before (the English / العربية button keeps a cookie)
    are sent to /ar/ when they open /. The page has one form, "Book a demo".
    """
    current = translation.get_language()
    path = request.get_full_path()
    if request.method in ("GET", "HEAD") and current == settings.LANGUAGE_CODE:
        chosen = request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME)
        if chosen in SUPPORTED and chosen != current:
            return HttpResponseRedirect(translate_url(path, chosen))
    # The same two things the restaurant pages work out (see ordering/language.py), so the
    # shared English / العربية button and the search-engine links work here too.
    request.page_in = {code: translate_url(reverse("home"), code) for code in SUPPORTED}
    other = "en" if current == "ar" else "ar"
    request.other_language = {"code": other, "url": request.page_in[other]}

    limit_error = ""
    if request.method == "POST":
        form = DemoRequestForm(request.POST)
        if _too_many(request):
            limit_error = _("Too many requests from this connection. Please try again later.")
        elif form.is_valid():
            _count_request(request)
            sent = "1"
            if not form.is_spam():
                if _already_requested(form.cleaned_data["phone"]):
                    sent = "already"  # nothing is saved; the page says we're on it
                else:
                    demo = form.save(commit=False)
                    demo.language = current
                    demo.save()
            # Go back to the page with a GET, so refreshing doesn't send the form twice.
            return redirect(reverse("home") + f"?sent={sent}#demo")
    else:
        form = DemoRequestForm()

    return render(request, "marketing/home.html", {
        # The business name, from BRAND_NAME in config/settings.py (one place to change it).
        "brand": settings.BRAND_NAME.get(current) or settings.BRAND_NAME["en"],
        "brand_other": settings.BRAND_NAME["ar" if current == "en" else "en"],
        "brand_mark": settings.BRAND_MARK,
        "form": form,
        "sent": request.GET.get("sent") == "1",
        "already_sent": request.GET.get("sent") == "already",
        "limit_error": limit_error,
        "demo_menu_url": reverse("menu", args=[DEMO_MENU]),
        "staff_url": reverse("staff_home") if request.user.is_authenticated else reverse("login"),
    })
