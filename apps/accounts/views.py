from django.conf import settings
from django.contrib.auth.views import LoginView
from django.utils.translation import gettext as _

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
        return super().form_valid(form)
