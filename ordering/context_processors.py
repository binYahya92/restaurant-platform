"""Values every page template can use without its view passing them in."""
from django.conf import settings
from django.utils.translation import get_language


def platform_brand(request):
    """Our own business name and website, for the footer on the customer pages."""
    language = "ar" if (get_language() or "").startswith("ar") else "en"
    return {
        "platform_name": settings.BRAND_NAME[language],
        "platform_domain": settings.BRAND_DOMAIN,
        # Arabic pages link to the Arabic home page.
        "platform_url": f"https://{settings.BRAND_DOMAIN}/" + ("ar/" if language == "ar" else ""),
    }
