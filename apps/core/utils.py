from django.core.cache import cache


def client_ip(request) -> str:
    # REMOTE_ADDR only: X-Forwarded-For is client-controlled unless a trusted proxy rewrites it.
    return request.META.get("REMOTE_ADDR", "")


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
