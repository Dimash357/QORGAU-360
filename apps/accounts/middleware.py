from django.contrib.auth import logout

SESSION_EPOCH_KEY = "account_epoch"


class SessionEpochMiddleware:
    """Ends sessions that were revoked by raising User.session_epoch.

    Students stay logged in for months on their phone; a lost phone or a
    "log out everywhere" press must still end those sessions at once."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            if request.session.get(SESSION_EPOCH_KEY, 0) != user.session_epoch:
                logout(request)
        return self.get_response(request)
