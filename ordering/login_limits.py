"""Slow down password guessing on the staff login page and the admin login page.

Without this, a script could try thousands of passwords a minute, forever.

The rules:
- 5 wrong passwords for the same username from the same internet address within
  15 minutes: that username is blocked from that address for 15 minutes.
- 20 wrong passwords from one address (any usernames) within 15 minutes:
  that address is blocked for 15 minutes.
While blocked, even the right password is refused, so guessing is pointless.

We deliberately never block a username for everyone: then a prankster could type
your cook's username wrong 5 times and lock them out in the middle of dinner.

Counts are kept in Django's cache. On your laptop that is the built-in memory cache,
which forgets everything when the server restarts. On Railway it is a database table,
shared by all web server processes and kept across restarts (see config/settings.py).
"""
from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.utils.translation import gettext_lazy

from .client_ip import client_ip

MAX_FAILURES_PER_USERNAME = 5
MAX_FAILURES_PER_ADDRESS = 20
BLOCK_SECONDS = 15 * 60

# gettext_lazy: shown in the staff member's language on the staff login page.
TOO_MANY_MESSAGE = gettext_lazy("Too many wrong passwords. Please wait 15 minutes and try again.")


def client_address(request):
    # The visitor's real address, also behind Railway's proxy (see ordering/client_ip.py).
    return client_ip(request)


def _username_key(username, address):
    # Usernames are compared without case, like the login itself mostly is for people.
    return f"login-fail:user:{address}:{(username or '').strip().lower()}"


def _address_key(address):
    return f"login-fail:addr:{address}"


def is_blocked(username, address):
    return (
        cache.get(_username_key(username, address), 0) >= MAX_FAILURES_PER_USERNAME
        or cache.get(_address_key(address), 0) >= MAX_FAILURES_PER_ADDRESS
    )


def _bump(key):
    # add() only starts the 15-minute clock on the first failure; later failures don't extend it.
    cache.add(key, 0, BLOCK_SECONDS)
    try:
        cache.incr(key)
    except ValueError:  # the entry expired between add() and incr()
        cache.set(key, 1, BLOCK_SECONDS)


def record_failure(username, address):
    _bump(_username_key(username, address))
    _bump(_address_key(address))


def clear_failures(username, address):
    """A successful login forgets that username's wrong tries (the address count stays)."""
    cache.delete(_username_key(username, address))


class LoginLimitMixin:
    """Add to a Django login form to apply the rules above."""

    def clean(self):
        username = self.cleaned_data.get("username", "")
        address = client_address(self.request)
        if is_blocked(username, address):
            raise forms.ValidationError(TOO_MANY_MESSAGE, code="too_many_attempts")
        try:
            cleaned = super().clean()
        except forms.ValidationError:
            record_failure(username, address)
            raise
        clear_failures(username, address)
        return cleaned


class StaffLoginForm(LoginLimitMixin, AuthenticationForm):
    """The staff login page (/login/)."""


class AdminLoginForm(LoginLimitMixin, AdminAuthenticationForm):
    """The Django admin login page (/admin/login/ on your laptop; see ADMIN_URL in settings)."""
