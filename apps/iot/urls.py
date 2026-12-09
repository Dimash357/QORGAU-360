from django.urls import path

from . import api, views

app_name = "iot"

urlpatterns = [
    path("api/iot/v1/telemetry", api.telemetry, name="api_telemetry"),
    path("api/iot/v1/heartbeat", api.heartbeat, name="api_heartbeat"),
    path("dispatch/iot/", views.dashboard, name="dashboard"),
    path("dispatch/iot/<int:pk>/", views.device_detail, name="device"),
    path("dispatch/iot/<int:pk>/thresholds/", views.thresholds, name="thresholds"),
    path("dispatch/iot/alerts/<int:pk>/ack/", views.acknowledge, name="ack"),
]
