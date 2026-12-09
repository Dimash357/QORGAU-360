from django.urls import path

from . import views

app_name = "analytics"

urlpatterns = [
    path("dispatch/analytics/", views.dashboard, name="dashboard"),
    path("dispatch/analytics/export.csv", views.export_csv, name="export"),
]
