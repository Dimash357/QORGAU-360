from django.conf import settings

from .models import EmergencyEvent


def emergency(request):
    if request.path.startswith("/admin/"):
        return {}
    return {"active_emergency": EmergencyEvent.objects.active().first(), "demo_mode": settings.DEMO_MODE,
            "robots_enabled": settings.ROBOTS_ENABLED}
