from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

from apps.core.audit import log_action


@receiver(user_logged_in)
def on_login(sender, request, user, **kwargs):
    log_action("auth.login", request=request, actor=user, target=f"user:{user.pk}")


@receiver(user_logged_out)
def on_logout(sender, request, user, **kwargs):
    if user is not None:
        log_action("auth.logout", request=request, actor=user, target=f"user:{user.pk}")


@receiver(user_login_failed)
def on_login_failed(sender, credentials, request=None, **kwargs):
    # The username is kept for incident investigation; passwords are never stored.
    log_action("auth.login_failed", request=request, details=f"username={credentials.get('username', '')[:60]}")


@receiver(user_logged_in)
def remember_session_epoch(sender, request, user, **kwargs):
    # Sessions started before a revocation carry an older epoch and are ended by SessionEpochMiddleware.
    from .middleware import SESSION_EPOCH_KEY

    if request is not None and hasattr(request, "session"):
        request.session[SESSION_EPOCH_KEY] = user.session_epoch
