import secrets

from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.permissions import coordinator_required, staff_required
from apps.campus.models import Zone
from apps.core.utils import client_ip, rate_limited
from apps.incidents.forms import ZoneChoiceField

from . import services
from .models import BlockedPassage, SafetyCheckin

DEVICE_COOKIE = "qorgau_device"
DEVICE_COOKIE_AGE = 60 * 60 * 24 * 365


def _zones():
    return Zone.objects.select_related("floor__building").exclude(kind=Zone.Kind.EXIT).order_by(
        "floor__building", "floor__number", "name"
    )


class CheckinForm(forms.Form):
    status = forms.ChoiceField(choices=SafetyCheckin.Status.choices)
    zone = ZoneChoiceField(queryset=Zone.objects.none(), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["zone"].queryset = _zones()


class ActivateForm(forms.Form):
    is_drill = forms.BooleanField(required=False)
    note = forms.CharField(max_length=300, required=False)


class BlockForm(forms.Form):
    zone = ZoneChoiceField(queryset=Zone.objects.none(), label=gettext_lazy("Проход"))
    note = forms.CharField(max_length=200, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["zone"].queryset = Zone.objects.select_related("floor").filter(
            kind__in=[Zone.Kind.CORRIDOR, Zone.Kind.STAIRS, Zone.Kind.EXIT, Zone.Kind.HALL]
        ).order_by("floor__number", "name")


@require_http_methods(["GET", "POST"])
def public(request):
    event = services.active_event()
    device_token = request.COOKIES.get(DEVICE_COOKIE) or ""
    if len(device_token) > 64:
        device_token = ""
    checkin = None
    if event and device_token:
        checkin = event.checkins.filter(device_hash=services.device_hash(device_token)).select_related("incident").first()

    form = CheckinForm(initial={"zone": request.GET.get("zone")})
    if request.method == "POST":
        if event is None:
            messages.info(request, _("Режим ЧС уже выключен."))
            return redirect("emergency:public")
        form = CheckinForm(request.POST)
        if rate_limited(f"checkin:{client_ip(request)}", 20, 600):
            messages.error(request, _("Слишком много отметок с этого устройства. Если нужна помощь, позвоните 112."))
        elif form.is_valid():
            device_token = device_token or secrets.token_urlsafe(24)
            try:
                checkin = services.record_checkin(
                    event,
                    status=form.cleaned_data["status"],
                    zone=form.cleaned_data["zone"],
                    device_token=device_token,
                    reporter=request.user,
                    request=request,
                )
            except services.EmergencyError as exc:
                messages.error(request, str(exc))
            else:
                response = redirect("emergency:public")
                response.set_cookie(
                    DEVICE_COOKIE, device_token, max_age=DEVICE_COOKIE_AGE, httponly=True, samesite="Lax",
                    secure=request.is_secure(),
                )
                if checkin.status == SafetyCheckin.Status.SAFE:
                    messages.success(request, _("Отметка сохранена: вы в безопасности."))
                else:
                    messages.success(request, _("Запрос помощи отправлен диспетчеру. Оставайтесь на месте, если это безопасно."))
                return response
    return render(request, "emergency/public.html", {"event": event, "checkin": checkin, "form": form})


@staff_required
@require_GET
def control(request):
    summary = services.emergency_summary()
    context = {"summary": summary, "block_form": BlockForm(), "can_control": request.user.is_coordinator}
    if summary:
        event = summary["event"]
        context["help_requests"] = event.checkins.filter(status=SafetyCheckin.Status.NEED_HELP).select_related(
            "zone__floor", "incident"
        )[:50]
    return render(request, "emergency/control.html", context)


@coordinator_required
@require_POST
def activate(request):
    form = ActivateForm(request.POST)
    if form.is_valid():
        try:
            services.activate(request.user, is_drill=form.cleaned_data["is_drill"], note=form.cleaned_data["note"], request=request)
            messages.success(request, _("Режим землетрясения включён. Студенты видят предупреждение и инструкции."))
        except services.EmergencyError as exc:
            messages.error(request, str(exc))
    return redirect("emergency:control")


@coordinator_required
@require_POST
def deactivate(request):
    try:
        services.deactivate(request.user, request=request)
        messages.success(request, _("Режим ЧС выключен."))
    except services.EmergencyError as exc:
        messages.error(request, str(exc))
    return redirect("emergency:control")


@coordinator_required
@require_POST
def block(request):
    event = services.active_event()
    form = BlockForm(request.POST)
    if event is None:
        messages.error(request, _("Отмечать недоступные проходы можно только в режиме ЧС."))
    elif form.is_valid():
        services.block_passage(event, form.cleaned_data["zone"], form.cleaned_data["note"], request.user, request=request)
        messages.success(request, _("Проход отмечен как недоступный."))
    else:
        messages.error(request, _("Выберите проход."))
    return redirect("emergency:control")


@coordinator_required
@require_POST
def unblock(request, pk):
    passage = get_object_or_404(BlockedPassage, pk=pk, event__ended_at__isnull=True)
    services.unblock_passage(passage, request.user, request=request)
    messages.success(request, _("Отметка о недоступном проходе снята."))
    return redirect("emergency:control")
