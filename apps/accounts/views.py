from django.conf import settings
from django.contrib.auth import get_user_model, logout
from django.contrib.auth.decorators import login_required
from django.db.models import F
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.models import Role
from apps.accounts.permissions import role_required
from apps.core.audit import log_action
from apps.core.utils import client_ip, rate_limit_reached, rate_limited, reset_rate_limit


class ThrottledLoginView(LoginView):
    """Login with a per-IP and per-username limit on failed attempts."""

    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def _keys(self, username: str) -> list[str]:
        return [f"login-ip:{client_ip(self.request)}", f"login-user:{username.lower()[:150]}"]

    def post(self, request, *args, **kwargs):
        keys = self._keys(request.POST.get("username", ""))
        if any(rate_limit_reached(k, settings.LOGIN_RATE_LIMIT) for k in keys):
            # Do not even check the password while the limit is active.
            context = self.get_context_data(
                form=self.get_form_class()(request),
                throttled_message=_("Слишком много неудачных попыток входа. Повторите через 15 минут."),
            )
            return self.render_to_response(context, status=429)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        for key in self._keys(self.request.POST.get("username", "")):
            rate_limited(key, settings.LOGIN_RATE_LIMIT, settings.LOGIN_RATE_WINDOW)
        return super().form_invalid(form)

    def form_valid(self, form):
        reset_rate_limit(self._keys(form.get_user().username)[1])
        response = super().form_valid(form)
        if form.get_user().role == Role.STUDENT:
            self.request.session.set_expiry(settings.STUDENT_SESSION_AGE)
        return response

    def get_default_redirect_url(self):
        if self.request.user.role == Role.STUDENT:
            return reverse("home")
        return super().get_default_redirect_url()


@role_required(Role.SECURITY, Role.MEDICAL, Role.POLICE)
@require_POST
def set_duty(request):
    # The wanted state is sent explicitly, so a repeated submit cannot flip it back.
    request.user.on_duty = request.POST.get("on_duty") == "1"
    request.user.save(update_fields=["on_duty"])
    log_action("duty.on" if request.user.on_duty else "duty.off", request=request, actor=request.user, target=f"user:{request.user.pk}")
    return redirect("incidents:dashboard")


def revoke_sessions(user) -> None:
    """End every session of the user on every device."""
    get_user_model().objects.filter(pk=user.pk).update(session_epoch=F("session_epoch") + 1)


@login_required
@require_POST
def logout_everywhere(request):
    user = request.user
    revoke_sessions(user)
    log_action("auth.logout_everywhere", request=request, actor=user, target=f"user:{user.pk}")
    logout(request)
    return redirect("accounts:login")
