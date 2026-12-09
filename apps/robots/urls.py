from django.urls import path

from .guard import robots_enabled
from . import api, views

app_name = "robots"

urlpatterns = [
    path("dispatch/robots/", robots_enabled(views.fleet), name="fleet"),
    path("dispatch/robots/<int:pk>/return/", robots_enabled(views.return_to_base), name="return"),
    path("api/robots/v1/command", robots_enabled(api.command), name="api_command"),
    path("api/robots/v1/state", robots_enabled(api.state), name="api_state"),
]
