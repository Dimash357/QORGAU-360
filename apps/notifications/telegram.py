"""Minimal Telegram Bot API client (sendMessage only), standard library based."""

import json
import urllib.error
import urllib.request

from django.conf import settings

API_URL = "https://api.telegram.org/bot{token}/{method}"


class TelegramError(Exception):
    """A failed call. `retryable` is False when repeating it cannot help
    (wrong chat ID, bot blocked by the user, bad token)."""

    def __init__(self, message: str, retryable: bool = True, retry_after: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after


def is_configured() -> bool:
    return bool(settings.TELEGRAM_BOT_TOKEN)


def call(method: str, payload: dict | None = None) -> dict:
    url = API_URL.format(token=settings.TELEGRAM_BOT_TOKEN, method=method)
    data = json.dumps(payload or {}).encode()
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=settings.TELEGRAM_TIMEOUT) as response:  # nosec B310 - fixed https API_URL
            body = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        # The token is part of the URL, so never include the URL in errors.
        retry_after = None
        description = ""
        try:
            details = json.loads(exc.read().decode())
            description = str(details.get("description", ""))[:150]
            retry_after = int((details.get("parameters") or {}).get("retry_after") or 0) or None
        except (ValueError, OSError, AttributeError, TypeError):
            pass
        # 429 (too many requests) and server errors are temporary; other 4xx are not.
        retryable = exc.code == 429 or exc.code >= 500
        message = f"HTTP {exc.code}" + (f": {description}" if description else "")
        raise TelegramError(message, retryable=retryable, retry_after=retry_after) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TelegramError(f"Network error: {type(exc).__name__}") from None
    except ValueError:
        raise TelegramError("Invalid response") from None
    if not body.get("ok"):
        raise TelegramError(str(body.get("description", "Unknown error"))[:200], retryable=False)
    return body.get("result", {})


def send_message(chat_id: str, text: str, button_text: str = "", button_url: str = "") -> None:
    payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    # Telegram rejects inline buttons with non-public URLs (localhost, LAN IPs).
    if button_url.startswith("https://"):
        payload["reply_markup"] = {"inline_keyboard": [[{"text": button_text, "url": button_url}]]}
    call("sendMessage", payload)
