"""Which language a page is shown in.

The web address decides:
- /ar/menu/<restaurant>/...  is Arabic.
- /menu/<restaurant>/...     is English, unless this customer should see Arabic
                             (see customer_language below), in which case they are
                             sent to the /ar/ address.
- Kitchen, owner and admin pages are always English.

Search engines get one fixed language per address, so both versions can be found.
"""
from functools import wraps

from django.conf import settings
from django.http import HttpResponseRedirect
from django.urls import translate_url
from django.utils import translation

from .models import Restaurant

SUPPORTED = {code for code, _name in settings.LANGUAGES}


class UrlLanguageMiddleware:
    """Switch on the language named at the start of the address (/ar/...), else English.

    Django's own LocaleMiddleware would also follow the browser's language on every
    page, including the kitchen screen and the admin. We only want the address to count.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        language = translation.get_language_from_path(request.path_info) or settings.LANGUAGE_CODE
        translation.activate(language)
        request.LANGUAGE_CODE = language
        try:
            response = self.get_response(request)
        finally:
            translation.activate(settings.LANGUAGE_CODE)  # the next request starts from English
        response.headers.setdefault("Content-Language", language)
        return response


def wanted_language(request, subdomain):
    """The customer's own choice (the English / العربية button, kept in a cookie), else the restaurant's default."""
    chosen = request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME)
    if chosen in SUPPORTED:
        return chosen
    default = (
        Restaurant.objects.filter(subdomain=subdomain)
        .values_list("default_language", flat=True)
        .first()
    )
    return default if default in SUPPORTED else settings.LANGUAGE_CODE


def customer_language(view):
    """Decorator for customer views.

    On an English address, a customer who should see Arabic is redirected to the
    /ar/ address (only for plain page visits; form posts are left alone).
    It also works out the address of this page in the other language, for the
    English / العربية button and for the search-engine links on the menu page.
    """
    @wraps(view)
    def wrapper(request, subdomain, *args, **kwargs):
        current = translation.get_language()
        path = request.get_full_path()
        if request.method in ("GET", "HEAD") and current == settings.LANGUAGE_CODE:
            wanted = wanted_language(request, subdomain)
            if wanted != current:
                return HttpResponseRedirect(translate_url(path, wanted))
        request.page_in = {code: translate_url(path, code) for code in SUPPORTED}
        other = "en" if current == "ar" else "ar"
        request.other_language = {"code": other, "url": request.page_in[other]}
        return view(request, subdomain, *args, **kwargs)
    return wrapper
