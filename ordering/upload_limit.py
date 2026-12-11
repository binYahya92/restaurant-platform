"""Refuse very large requests before Django reads them.

Each photo form already refuses a photo over 10 MB, but only after the whole file has been
received. Without this, someone could send a 2 GB "photo" and fill the server's memory or disk.
The settings page can send a logo and a cover photo together (up to 10 MB each), so the
limit is a little above 20 MB. Change MAX_REQUEST_BYTES in config/settings.py if needed.
"""
from django.conf import settings
from django.http import HttpResponse


class MaxRequestSizeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        limit = getattr(settings, "MAX_REQUEST_BYTES", None)
        try:
            size = int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            size = 0
        if limit and size > limit:
            megabytes = limit // (1024 * 1024)
            return HttpResponse(
                f"That upload is too large (the limit is {megabytes} MB). "
                "Please go back and choose a smaller photo.",
                status=413,
                content_type="text/plain; charset=utf-8",
            )
        return self.get_response(request)
