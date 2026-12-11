"""Find the visitor's real internet address.

On your laptop the visitor connects straight to Django, so REMOTE_ADDR is their address.
On Railway every visitor reaches us through Railway's proxy, so REMOTE_ADDR is the proxy's
address and would be the same for everyone. That would make the order and login limits
block all customers at once. Railway's proxy writes the real address into the X-Real-IP
header and overwrites any copy a visitor tries to send, so we read that header instead.

Which header to trust is the CLIENT_IP_HEADER setting (see config/settings.py). Only trust a
header that your own proxy always overwrites, otherwise anyone could fake their address.
"""
from django.conf import settings


def client_ip(request):
    if request is None:
        return ""
    header = getattr(settings, "CLIENT_IP_HEADER", "")
    if header:
        # A header can hold a list ("a, b"); the first entry is the visitor.
        value = request.META.get(header, "").split(",")[0].strip()
        if value:
            return value
    return request.META.get("REMOTE_ADDR", "")
