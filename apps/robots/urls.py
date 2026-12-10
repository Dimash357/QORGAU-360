from django.urls import path

from .guard import robots_enabled
from . import api, views

app_name = "robots"

urlpatterns = [
    path("dispatch/robots/", robots_enabled(views.fleet), name="fleet"),
    path("dispatch/robots/<int:pk>/return/", robots_enabled(views.return_to_base), name="return"),
    path("dispatch/robots/<int:pk>/control/", robots_enabled(views.control_page), name="control"),
    path("dispatch/robots/<int:pk>/control/status/", robots_enabled(views.control_status), name="control_status"),
    path("dispatch/robots/<int:pk>/control/take/", robots_enabled(views.control_take), name="control_take"),
    path("dispatch/robots/<int:pk>/control/release/", robots_enabled(views.control_release), name="control_release"),
    path("dispatch/robots/<int:pk>/control/drive/", robots_enabled(views.control_drive), name="control_drive"),
    path("dispatch/robots/<int:pk>/control/command/", robots_enabled(views.control_command), name="control_command"),
    path("dispatch/robots/<int:pk>/control/frame.jpg", robots_enabled(views.control_frame), name="control_frame"),
    path("api/robots/v1/command", robots_enabled(api.command), name="api_command"),
    path("api/robots/v1/control", robots_enabled(api.control_poll), name="api_control"),
    path("api/robots/v1/commands/<int:pk>/ack", robots_enabled(api.command_ack), name="api_command_ack"),
    path("api/robots/v1/frame", robots_enabled(api.frame), name="api_frame"),
    path("api/robots/v1/state", robots_enabled(api.state), name="api_state"),
]
