import ipaddress

from django.conf import settings
from django.core.cache import cache


def client_ip(request) -> str:
    """Address used for rate limits.

    By default REMOTE_ADDR only: X-Forwarded-For is client-controlled. Behind N reverse
    proxies that each append to X-Forwarded-For, set TRUSTED_PROXY_COUNT=N: the address
    added by the outermost trusted proxy is used, and anything a client prepended is ignored.
    """
    remote = request.META.get("REMOTE_ADDR", "")
    count = getattr(settings, "TRUSTED_PROXY_COUNT", 0)
    if count <= 0:
        return remote
    hops = [h.strip() for h in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if h.strip()]
    if len(hops) < count:
        return remote
    candidate = hops[-count]
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        return remote
    return candidate


def rate_limited(key: str, limit: int, window: int) -> bool:
    """Count one hit for `key`; return True when the limit for the window is exceeded."""
    cache_key = f"rl:{key}"
    if cache.add(cache_key, 1, window):
        return False
    try:
        count = cache.incr(cache_key)
    except ValueError:  # expired between add() and incr()
        cache.add(cache_key, 1, window)
        return False
    return count > limit


def rate_limit_reached(key: str, limit: int) -> bool:
    """Check a counter without incrementing it."""
    return (cache.get(f"rl:{key}") or 0) >= limit


def reset_rate_limit(key: str) -> None:
    cache.delete(f"rl:{key}")
