from django.urls import path

from . import views

app_name = "campus"

urlpatterns = [
    path("", views.overview, name="overview"),
    path("floors/<int:pk>/", views.floor_detail, name="floor"),
    path("floors/<int:floor_pk>/print/", views.print_sheet, name="print"),
    path("zones/<int:zone_pk>/qr/", views.create_qr, name="create_qr"),
    path("qr/<int:pk>/toggle/", views.toggle_qr, name="toggle_qr"),
    path("qr/<int:pk>.png", views.qr_png, name="qr_png"),
]
