"""Which language the kitchen and owner pages are shown in (English or Arabic).

Each staff login has its own choice (StaffProfile.language), set with the
English / العربية button in the page header. It follows that person to every
device, so two cooks sharing one kitchen tablet each see their own language
after logging in. A superuser has no staff profile, so their choice is kept
in their login session instead.

The login page comes before we know who you are, so it uses the last choice
made in this browser (the "staff_language" cookie, set by the same button).

Customer pages are not affected: they follow the web address (/ar/...), see
ordering/language.py. The Django admin stays English.
"""
from django.conf import settings
from django.utils import translation

COOKIE_NAME = "staff_language"
SESSION_KEY = "staff_language"
COOKIE_AGE = 60 * 60 * 24 * 365  # remember the choice in this browser for a year
SUPPORTED = {code for code, _name in settings.LANGUAGES}

_staff_url_names = None


def staff_url_names():
    """Names of the kitchen and owner pages: every page in ordering/urls.py's urlpatterns,
    plus the login and logout pages. Customer pages are in customer_patterns, so they are not here."""
    global _staff_url_names
    if _staff_url_names is None:
        from . import urls
        _staff_url_names = {p.name for p in urls.urlpatterns if p.name} | {"login", "logout"}
    return _staff_url_names


def staff_language(request):
    """The language this staff member chose, else the last one chosen in this browser, else English."""
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        profile = getattr(user, "staff_profile", None)
        if profile is not None and profile.language in SUPPORTED:
            return profile.language
        chosen = request.session.get(SESSION_KEY)
        if chosen in SUPPORTED:
            return chosen
    chosen = request.COOKIES.get(COOKIE_NAME)
    return chosen if chosen in SUPPORTED else settings.LANGUAGE_CODE


class StaffLanguageMiddleware:
    """Switch the kitchen and owner pages to the staff member's language.

    Runs after the login check (it needs request.user) and after Django has found
    which page was asked for, so it only touches staff pages. UrlLanguageMiddleware
    (ordering/language.py) puts English back after every request.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        if match is not None and not match.namespace and match.url_name in staff_url_names():
            language = staff_language(request)
            translation.activate(language)
            request.LANGUAGE_CODE = language
        return None
