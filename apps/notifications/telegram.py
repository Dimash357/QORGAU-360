"""Minimal Telegram Bot API client (sendMessage only), standard library based."""

import json
import urllib.error
import urllib.request

from django.conf import settings

API_URL = "https://api.telegram.org/bot{token}/{method}"


class TelegramError(Exception):
    pass


def is_configured() -> bool:
    return bool(settings.TELEGRAM_BOT_TOKEN)


def call(method: str, payload: dict | None = None) -> dict:
    url = API_URL.format(token=settings.TELEGRAM_BOT_TOKEN, method=method)
    data = json.dumps(payload or {}).encode()
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=settings.TELEGRAM_TIMEOUT) as response:
            body = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        # The token is part of the URL, so never include the URL in errors.
        raise TelegramError(f"HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TelegramError(f"Network error: {type(exc).__name__}") from None
    except ValueError:
        raise TelegramError("Invalid response") from None
    if not body.get("ok"):
        raise TelegramError(str(body.get("description", "Unknown error"))[:200])
    return body.get("result", {})


def send_message(chat_id: str, text: str, button_text: str = "", button_url: str = "") -> None:
    payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    # Telegram rejects inline buttons with non-public URLs (localhost, LAN IPs).
    if button_url.startswith("https://"):
        payload["reply_markup"] = {"inline_keyboard": [[{"text": button_text, "url": button_url}]]}
    call("sendMessage", payload)
