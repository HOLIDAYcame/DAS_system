from django.urls import path

from . import views

urlpatterns = [
    path("", views.repair_list, name="repair_list"),
    path("linen/", views.linen_list, name="linen_list"),
    path("laundry/", views.laundry_view, name="laundry_view"),
]
