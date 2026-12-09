import time

from django.core.management.base import BaseCommand, CommandError

from apps.iot import simulator
from apps.iot.models import Device


class Command(BaseCommand):
    help = "Симулятор IoT-датчиков (только устройства с отметкой «симулятор»)."

    def add_arguments(self, parser):
        parser.add_argument("--anomaly", choices=sorted(simulator.ANOMALY), help="Отправить одно аномальное значение.")
        parser.add_argument("--device", type=int, help="ID симулируемого устройства.")
        parser.add_argument("--loop", action="store_true", help="Отправлять нормальные значения каждые --interval секунд.")
        parser.add_argument("--interval", type=float, default=10)

    def handle(self, *args, anomaly=None, device=None, loop=False, interval=10, **options):
        from django.conf import settings

        settings.DEMO_MODE = True  # the command is an explicit request to simulate
        target = None
        if device is not None:
            target = Device.objects.filter(pk=device, is_simulated=True).first()
            if target is None:
                raise CommandError("Устройство не найдено или не помечено как симулятор.")
        if anomaly:
            try:
                used = simulator.trigger_anomaly(anomaly, target)
            except ValueError as exc:
                raise CommandError(str(exc)) from None
            self.stdout.write(f"Симуляция: {anomaly} → {used.name} ({used.zone})")
            return
        while True:
            count = simulator.tick()
            self.stdout.write(f"Симуляция: обновлено устройств: {count}")
            if not loop:
                return
            time.sleep(interval)
