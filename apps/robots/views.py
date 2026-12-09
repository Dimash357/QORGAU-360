from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import coordinator_required

from . import services
from .models import Robot


@coordinator_required
@require_GET
def fleet(request):
    template = "robots/_fleet.html" if request.headers.get("HX-Request") else "robots/fleet.html"
    return render(request, template, {"fleet": services.fleet(), "travel_seconds": services.travel_seconds()})


@coordinator_required
@require_POST
def return_to_base(request, pk):
    robot = get_object_or_404(Robot, pk=pk, is_active=True)
    services.return_to_base(robot, request.user, request=request)
    messages.success(request, _("%(name)s возвращается на базу (симуляция).") % {"name": robot.name})
    return redirect("robots:fleet")
