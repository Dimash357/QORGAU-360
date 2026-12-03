from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

from .models import Role


def role_required(*roles):
    """Allow only active users whose role is in `roles`."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not user.is_active or user.role not in roles:
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


staff_required = role_required(Role.ADMIN, Role.DISPATCHER, Role.SECURITY, Role.MEDICAL)
# Incident pages are also open to police, who only see what was handed to them.
incident_staff_required = role_required(Role.ADMIN, Role.DISPATCHER, Role.SECURITY, Role.MEDICAL, Role.POLICE)
coordinator_required = role_required(Role.ADMIN, Role.DISPATCHER)
admin_required = role_required(Role.ADMIN)
