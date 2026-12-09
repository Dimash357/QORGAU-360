from functools import wraps

from django.conf import settings
from django.http import Http404


def robots_enabled(view):
    """Robots are off unless ROBOTS_ENABLED: every robot page and API answers 404."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not settings.ROBOTS_ENABLED:
            raise Http404
        return view(request, *args, **kwargs)

    return wrapper
