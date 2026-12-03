from .models import EmergencyEvent


def emergency(request):
    if request.path.startswith("/admin/"):
        return {}
    return {"active_emergency": EmergencyEvent.objects.active().first()}
