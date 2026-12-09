import secrets

from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.permissions import coordinator_required, staff_required
from apps.campus.models import Zone
from apps.core.audit import log_action
from apps.core.utils import client_ip, rate_limited
from django.db.models import Count
from apps.incidents.forms import ZoneChoiceField

from . import services
from .models import BlockedPassage, EmergencyEvent, SafetyCheckin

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
    kind = forms.ChoiceField(choices=EmergencyEvent.Kind.choices, required=False)
    is_drill = forms.BooleanField(required=False)
    note = forms.CharField(max_length=300, required=False)
    # A real (not drill) event alerts everyone: the coordinator re-enters the password.
    password = forms.CharField(required=False, widget=forms.PasswordInput)

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        data = super().clean()
        data["kind"] = data.get("kind") or EmergencyEvent.Kind.EARTHQUAKE
        if not data.get("is_drill"):
            if not self.user or not self.user.check_password(data.get("password") or ""):
                raise forms.ValidationError(
                    _("Для реальной ЧС подтвердите включение своим паролем. Для тренировки отметьте «Учебная тревога».")
                )
        return data


class DeactivateForm(forms.Form):
    conclusion = forms.CharField(max_length=1000, required=False)


class BlockForm(forms.Form):
    zone = ZoneChoiceField(queryset=Zone.objects.none(), label=gettext_lazy("Проход"))
    note = forms.CharField(max_length=200, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["zone"].queryset = Zone.objects.select_related("floor").filter(
            kind__in=[Zone.Kind.CORRIDOR, Zone.Kind.STAIRS, Zone.Kind.EXIT, Zone.Kind.ENTRANCE, Zone.Kind.HALL]
        ).order_by("floor__number", "name")


@require_http_methods(["GET", "POST"])
def public(request):
    event = services.active_event()
    device_token = request.COOKIES.get(DEVICE_COOKIE) or ""
    if len(device_token) > 64:
        device_token = ""  # nosec B105 - an anonymous device id, not a password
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
    context = {
        "summary": summary, "block_form": BlockForm(), "can_control": request.user.is_coordinator,
        "kinds": EmergencyEvent.Kind.choices, "recent_events": EmergencyEvent.objects.filter(ended_at__isnull=False)[:5],
    }
    if summary:
        event = summary["event"]
        context["help_requests"] = event.checkins.filter(status=SafetyCheckin.Status.NEED_HELP).select_related(
            "zone__floor", "incident"
        )[:50]
    return render(request, "emergency/control.html", context)


@coordinator_required
@require_POST
def activate(request):
    form = ActivateForm(request.POST, user=request.user)
    if form.is_valid():
        data = form.cleaned_data
        try:
            event = services.activate(
                request.user, is_drill=data["is_drill"], note=data["note"], kind=data["kind"], request=request
            )
            messages.success(request, _("%(title)s — включено. Студенты видят предупреждение и инструкции.") % {"title": event.title})
        except services.EmergencyError as exc:
            messages.error(request, str(exc))
    else:
        log_action("emergency.activation_refused", request=request, details="password check failed")
        for error in form.non_field_errors():
            messages.error(request, error)
    return redirect("emergency:control")


@coordinator_required
@require_POST
def deactivate(request):
    form = DeactivateForm(request.POST)
    conclusion = form.cleaned_data["conclusion"] if form.is_valid() else ""
    try:
        event = services.deactivate(request.user, conclusion=conclusion, request=request)
        messages.success(request, _("Режим ЧС выключен. Итоговый отчёт сохранён."))
        return redirect("emergency:report", pk=event.pk)
    except services.EmergencyError as exc:
        messages.error(request, str(exc))
    return redirect("emergency:control")


@staff_required
@require_GET
def history(request):
    events = EmergencyEvent.objects.select_related("started_by").annotate(
        checkin_count=Count("checkins", distinct=True), incident_count=Count("incidents", distinct=True)
    )[:100]
    return render(request, "emergency/history.html", {"events": events, "section": "emergency"})


@staff_required
@require_GET
def report(request, pk):
    event = get_object_or_404(EmergencyEvent.objects.select_related("started_by", "ended_by"), pk=pk)
    return render(request, "emergency/report.html", {**services.event_report(event), "section": "emergency"})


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
