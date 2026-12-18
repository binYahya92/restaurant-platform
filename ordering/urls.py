from django.urls import path
from . import kitchen_app, views

# Pages customers see. config/urls.py serves these twice: in English at /menu/...
# and in Arabic at /ar/menu/... (Django's i18n_patterns adds the /ar/ part).
customer_patterns = [
    path("menu/<slug:subdomain>/", views.menu, name="menu"),
    path("menu/<slug:subdomain>/add/", views.add_to_cart, name="add_to_cart"),
    path("menu/<slug:subdomain>/cart/", views.cart, name="cart"),
    path("menu/<slug:subdomain>/cart/update/", views.update_cart, name="update_cart"),
    path("menu/<slug:subdomain>/checkout/", views.checkout, name="checkout"),
    path("menu/<slug:subdomain>/orders/<int:order_id>/success/", views.order_success, name="order_success"),
    path("menu/<slug:subdomain>/order/<str:token>/", views.order_status, name="order_status"),
    path("menu/<slug:subdomain>/order/<str:token>/data/", views.order_status_data, name="order_status_data"),
    path("menu/<slug:subdomain>/cart/set/", views.cart_set, name="cart_set"),
    path("menu/<slug:subdomain>/cart/add-with-options/", views.cart_add_with_options, name="cart_add_with_options"),
    path("menu/<slug:subdomain>/find-order/", views.find_order, name="find_order"),
    path("menu/<slug:subdomain>/my-orders/", views.past_orders, name="past_orders"),
    path("menu/<slug:subdomain>/order/<str:token>/cancel/", views.cancel_order, name="cancel_order"),
    path("menu/<slug:subdomain>/order/<str:token>/confirm-time/", views.confirm_pickup_time, name="confirm_pickup_time"),
]

# Kitchen and owner pages: never under /ar/. Each staff member picks English or Arabic
# with the button in the header (see ordering/staff_language.py).
urlpatterns = [
    path("menu/<slug:subdomain>/orders/", views.restaurant_orders, name="restaurant_orders"),
    path("menu/<slug:subdomain>/orders/partial/", views.orders_partial, name="orders_partial"),
    # Installing the kitchen screen as an app (see ordering/kitchen_app.py).
    path("menu/<slug:subdomain>/orders/app.webmanifest", kitchen_app.manifest, name="kitchen_manifest"),
    path("kitchen-sw.js", kitchen_app.service_worker, name="kitchen_service_worker"),
    path("menu/<slug:subdomain>/orders/<int:order_id>/status/", views.update_order_status, name="update_order_status"),
    path("menu/<slug:subdomain>/orders/<int:order_id>/delay/", views.delay_order, name="delay_order"),
    path("menu/<slug:subdomain>/orders/<int:order_id>/noted/", views.note_cancelled_order, name="note_cancelled_order"),
    path("menu/<slug:subdomain>/orders/<int:order_id>/pickup-time/", views.change_pickup_time, name="change_pickup_time"),
    path("menu/<slug:subdomain>/orders/ordering-status/", views.set_ordering_status, name="set_ordering_status"),
    path("menu/<slug:subdomain>/orders/log-out-devices/", views.log_out_devices, name="log_out_devices"),
    path("menu/<slug:subdomain>/orders/staff/", views.staff_page, name="staff_page"),
    path("menu/<slug:subdomain>/orders/staff/<int:pk>/password/", views.staff_password, name="staff_password"),
    path("menu/<slug:subdomain>/orders/staff/<int:pk>/active/", views.staff_set_active, name="staff_set_active"),
    path("staff/", views.staff_home, name="staff_home"),
    path("staff/language/", views.set_staff_language, name="set_staff_language"),
    path("menu/<slug:subdomain>/orders/availability/", views.menu_availability, name="menu_availability"),
    path("menu/<slug:subdomain>/orders/availability/set/", views.set_item_availability, name="set_item_availability"),
    path("menu/<slug:subdomain>/orders/availability/choice/", views.set_choice_availability, name="set_choice_availability"),
    path("menu/<slug:subdomain>/orders/menu/add/", views.dish_add, name="dish_add"),
    path("menu/<slug:subdomain>/orders/menu/<int:pk>/edit/", views.dish_edit, name="dish_edit"),
    path("menu/<slug:subdomain>/orders/menu/<int:pk>/hidden/", views.dish_set_hidden, name="dish_set_hidden"),
    path("menu/<slug:subdomain>/orders/menu/settings/", views.restaurant_settings, name="restaurant_settings"),
    path("menu/<slug:subdomain>/orders/menu/settings/closed-days/add/", views.closed_date_add, name="closed_date_add"),
    path("menu/<slug:subdomain>/orders/menu/settings/closed-days/<int:pk>/remove/", views.closed_date_remove, name="closed_date_remove"),
    path("menu/<slug:subdomain>/orders/menu/categories/add/", views.category_add, name="category_add"),
    path("menu/<slug:subdomain>/orders/menu/categories/<int:pk>/edit/", views.category_edit, name="category_edit"),
    path("menu/<slug:subdomain>/orders/menu/categories/<int:pk>/move/", views.category_move, name="category_move"),
    path("menu/<slug:subdomain>/orders/menu/categories/<int:pk>/delete/", views.category_delete, name="category_delete"),
    path("menu/<slug:subdomain>/orders/menu/options/", views.option_groups, name="option_groups"),
    path("menu/<slug:subdomain>/orders/menu/options/add/", views.option_group_add, name="option_group_add"),
    path("menu/<slug:subdomain>/orders/menu/options/<int:pk>/edit/", views.option_group_edit, name="option_group_edit"),
    path("menu/<slug:subdomain>/orders/menu/options/<int:pk>/delete/", views.option_group_delete, name="option_group_delete"),
    path("menu/<slug:subdomain>/orders/menu/options/<int:pk>/move/", views.option_group_move, name="option_group_move"),
    path("menu/<slug:subdomain>/orders/import/", views.import_upload, name="import_upload"),
    path("menu/<slug:subdomain>/orders/import/template.csv", views.import_template, name="import_template"),
    path("menu/<slug:subdomain>/orders/import/template.xlsx", views.import_template_xlsx, name="import_template_xlsx"),
    path("menu/<slug:subdomain>/orders/import/<int:pk>/", views.import_review, name="import_review"),
    path("menu/<slug:subdomain>/orders/photos/", views.dish_photos, name="dish_photos"),
    path("menu/<slug:subdomain>/orders/photos/<int:pk>/", views.dish_photo_set, name="dish_photo_set"),
    path("menu/<slug:subdomain>/orders/history/", views.order_history, name="order_history"),
]
