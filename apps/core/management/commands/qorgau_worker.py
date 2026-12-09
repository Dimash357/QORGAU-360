from django.conf import settings
from django.core.management.base import BaseCommand

from apps.core.worker import run_forever, run_jobs_once


class Command(BaseCommand):
    help = "Фоновые задачи: эскалация обращений, повтор уведомлений, состояние IoT и роботов."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Выполнить задачи один раз и выйти.")
        parser.add_argument("--interval", type=float, default=settings.WORKER_INTERVAL_SECONDS)

    def handle(self, *args, once=False, interval=None, **options):
        if once:
            for job, result in run_jobs_once().items():
                self.stdout.write(f"{job}: {result}")
            return
        self.stdout.write(f"QORGAU worker: каждые {interval} с. Остановить: Ctrl+C.")
        try:
            run_forever(interval)
        except KeyboardInterrupt:
            self.stdout.write("Остановлено.")
