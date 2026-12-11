""""Log out all devices" for a restaurant's staff.

Each staff member's StaffProfile has a session_version number. When someone logs in,
their login (session) remembers the number at that moment. Every staff page checks
that the two still match (staff_required in views.py). When an owner presses
"Log out all devices", every staff member's number goes up by one, so every login
that started earlier no longer matches and is logged out on its next page load
(the kitchen screen within 5 seconds, because it refreshes itself).

Logins from before this feature have no number saved; they count as 0, which matches
the starting number, so nobody is logged out when this is first deployed.
"""
from django.contrib.auth.signals import user_logged_in
from django.db.models import F
from django.dispatch import receiver

SESSION_KEY = "staff_session_version"


def _profile(user):
    return getattr(user, "staff_profile", None)


@receiver(user_logged_in)
def remember_version_on_login(sender, request, user, **kwargs):
    profile = _profile(user)
    if profile is not None and request is not None and hasattr(request, "session"):
        request.session[SESSION_KEY] = profile.session_version


def session_is_current(request):
    """False if an owner pressed "Log out all devices" after this login started."""
    profile = _profile(request.user)
    if profile is None:
        return True  # superusers and accounts without a restaurant aren't affected
    return request.session.get(SESSION_KEY, 0) == profile.session_version


def log_out_all_devices(restaurant, keep_request=None):
    """End every staff login of this restaurant. keep_request: this browser stays logged in."""
    restaurant.staff.update(session_version=F("session_version") + 1)
    if keep_request is not None:
        profile = _profile(keep_request.user)
        if profile is not None:
            profile.refresh_from_db(fields=["session_version"])
            keep_request.session[SESSION_KEY] = profile.session_version
