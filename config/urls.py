"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.conf.urls.i18n import i18n_patterns
from django.urls import path, include, re_path
from django.views.static import serve

from marketing.views import home
from ordering.login_limits import AdminLoginForm, StaffLoginForm
from ordering.urls import customer_patterns
from ordering.views import staff_logout

admin.site.login_form = AdminLoginForm

urlpatterns = [
    # The admin's address comes from DJANGO_ADMIN_URL (see config/settings.py).
    path(settings.ADMIN_URL, admin.site.urls),
    # Both login pages slow down password guessing (see ordering/login_limits.py).
    path("login/", auth_views.LoginView.as_view(template_name="ordering/login.html",
                                                authentication_form=StaffLoginForm), name="login"),
    path("logout/", staff_logout, name="logout"),
    # Django's built-in language switch: the English / العربية button posts here.
    path("i18n/", include("django.conf.urls.i18n")),
    path("", include("ordering.urls")),
]

# Customer pages: English at /menu/<restaurant>/..., Arabic at /ar/menu/<restaurant>/...
# The public home page works the same way: English at /, Arabic at /ar/.
# Each address always shows one language, so search engines can find both.
urlpatterns += i18n_patterns(
    path("", home, name="home"),
    path("", include(customer_patterns)),
    prefix_default_language=False,
)

# Uploaded photos. static() only works while DEBUG is on, so on the hosted site we add the
# same view by hand (see SERVE_MEDIA in config/settings.py).
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
elif settings.SERVE_MEDIA:
    urlpatterns += [
        re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
    ]
# Friendly "not found", "not allowed" and "something went wrong" pages (only when DEBUG = False).
handler404 = "ordering.errors.page_not_found"
handler403 = "ordering.errors.permission_denied"
handler500 = "ordering.errors.server_error"
