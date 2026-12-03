import logging

from .models import AuditLog
from .utils import client_ip

logger = logging.getLogger("qorgau.audit")


def log_action(action: str, *, request=None, actor=None, target: str = "", details: str = "") -> None:
    if actor is None and request is not None and request.user.is_authenticated:
        actor = request.user
    AuditLog.objects.create(
        actor=actor,
        action=action,
        target=str(target)[:80],
        details=details[:300],
        ip_address=(client_ip(request) or None) if request is not None else None,
    )
    logger.info("%s actor=%s target=%s", action, getattr(actor, "pk", None), target)
