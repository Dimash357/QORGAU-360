from django.urls import path

from . import views

app_name = "emergency"

urlpatterns = [
    path("emergency/", views.public, name="public"),
    path("dispatch/emergency/", views.control, name="control"),
    path("dispatch/emergency/activate/", views.activate, name="activate"),
    path("dispatch/emergency/deactivate/", views.deactivate, name="deactivate"),
    path("dispatch/emergency/block/", views.block, name="block"),
    path("dispatch/emergency/block/<int:pk>/clear/", views.unblock, name="unblock"),
]
