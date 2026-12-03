from django.shortcuts import render
from django.views.decorators.http import require_GET


@require_GET
def home(request):
    return render(request, "core/home.html")


def permission_denied(request, exception=None):
    return render(request, "core/error.html", {"code": 403}, status=403)


def page_not_found(request, exception=None):
    return render(request, "core/error.html", {"code": 404}, status=404)
