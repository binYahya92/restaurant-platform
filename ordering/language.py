"""Which language a customer page is shown in.

Order of choice:
1. The language the customer picked with the English / العربية button (a cookie).
2. Otherwise, the restaurant's default language.

Only customer pages use this. Kitchen and staff pages stay in English for now.
"""
from functools import wraps

from django.conf import settings
from django.utils import translation

from .models import Restaurant

SUPPORTED = {code for code, _name in settings.LANGUAGES}


def language_for(request, subdomain):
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
    """Decorator for customer views: run the view (and render its template) in the customer's language.

    translation.override() switches back afterwards, so the next request in the
    same server process starts from English again.
    """
    @wraps(view)
    def wrapper(request, subdomain, *args, **kwargs):
        lang = language_for(request, subdomain)
        with translation.override(lang):
            request.LANGUAGE_CODE = lang
            response = view(request, subdomain, *args, **kwargs)
        response.headers.setdefault("Content-Language", lang)
        return response
    return wrapper
