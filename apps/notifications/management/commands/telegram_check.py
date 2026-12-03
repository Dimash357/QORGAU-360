"""Check the Telegram bot and find chat IDs for staff accounts.

    python manage.py telegram_check              # bot name + chats that wrote /start to the bot
    python manage.py telegram_check --send 12345 # send a test message to a chat
"""

from django.core.management.base import BaseCommand, CommandError

from apps.notifications import telegram


class Command(BaseCommand):
    help = "Verify TELEGRAM_BOT_TOKEN and list chat IDs of people who messaged the bot."

    def add_arguments(self, parser):
        parser.add_argument("--send", metavar="CHAT_ID", help="Send a test message to this chat.")

    def handle(self, *args, send=None, **options):
        if not telegram.is_configured():
            raise CommandError("TELEGRAM_BOT_TOKEN is not set. Add it to .env first.")
        try:
            bot = telegram.call("getMe")
            self.stdout.write(self.style.SUCCESS(f"Bot: @{bot.get('username')}"))
            if send:
                telegram.send_message(send, "QORGAU 360: тестовое уведомление. Бот настроен.")
                self.stdout.write(self.style.SUCCESS(f"Test message sent to {send}."))
                return
            updates = telegram.call("getUpdates", {"limit": 100})
        except telegram.TelegramError as exc:
            raise CommandError(f"Telegram API error: {exc}") from None

        chats = {}
        for update in updates:
            chat = (update.get("message") or {}).get("chat")
            if chat:
                chats[chat["id"]] = " ".join(filter(None, [chat.get("first_name"), chat.get("last_name")])) or chat.get("title", "")
        if not chats:
            self.stdout.write("No chats yet. Ask each staff member to open the bot and send /start, then run again.")
        for chat_id, name in chats.items():
            self.stdout.write(f"{chat_id}\t{name}")
        self.stdout.write("Put the chat ID into the user's «Telegram chat ID» field in Django Admin.")
