"""Fill the database with clearly marked demo data.

    python manage.py seed_demo            # create what is missing
    python manage.py seed_demo --reset    # wipe incidents/emergency data, recreate demo incidents

The campus is the main IITU building, reconstructed from open sources
(apps/campus/plans/iitu.py). Campus structure and QR tokens survive --reset,
so printed demo QR codes keep working; --reset also removes the old schematic
demo building (code DEMO-A) if it is still in the database.
"""

import os
import random
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.campus.models import Building, Floor, QRCode, Zone
from apps.campus.plans import iitu
from apps.core.models import AuditLog
from apps.emergency.models import EmergencyEvent
from apps.incidents.models import RESPONSIBLE_ROLE, Incident, IncidentEvent, Status
from apps.iot.models import Device, DeviceAlert, DeviceKind, Reading
from apps.robots.models import Robot
from apps.incidents.services import create_incident

# The main IITU building, reconstructed from open sources (see apps/campus/plans/iitu.py).
PLAN = iitu
FLOOR_NUMBERS = range(1, 11)
LEGACY_DEMO_BUILDING = "DEMO-A"

USERS = [
    ("admin", "Администратор", "Демо", Role.ADMIN, True),
    ("dispatcher", "Айжан", "Нурланова", Role.DISPATCHER, False),
    ("security", "Ерлан", "Жумабаев", Role.SECURITY, False),
    ("security2", "Марат", "Ахметов", Role.SECURITY, False),
    ("medic", "Динара", "Касымова", Role.MEDICAL, False),
    ("student", "Алия", "Серикова", Role.STUDENT, False),
    ("police", "Нурлан", "Сейтов", Role.POLICE, False),
]

# Simulated sensors: floor, zone key, name, kind. Positions are for the demo, not a real installation.
DEMO_DEVICES = [
    (1, "lobby", "Вибрация · вестибюль", DeviceKind.VIBRATION),
    (1, "corridor", "SOS · 1 этаж", DeviceKind.SOS),
    (3, "corridor", "Дым · коридор 3 этажа", DeviceKind.SMOKE),
    (4, "r400", "ESP32 · каб. 400", DeviceKind.ESP32),
    (5, "library", "Температура · библиотека", DeviceKind.TEMPERATURE),
    (8, "corridor", "Вибрация · 8 этаж", DeviceKind.VIBRATION),
]

# floor, zone key (see the plan module), category, final status, minutes ago, description, staff username
INCIDENTS = [
    (1, "lobby", "medical", Status.NEW, 1, "Студенту стало плохо у входа, сидит на полу.", None),
    (4, "r400", "other", Status.NEW, 6, "Протекает потолок над розетками.", None),
    (3, "corridor", "security", Status.EN_ROUTE, 14, "Посторонний пытается пройти в служебные помещения.", "security"),
    (5, "library", "bullying", Status.ACCEPTED, 25, "Группа студентов преследует первокурсника.", "security2"),
    (1, "r104", "medical", Status.RESOLVED, 180, "Порез руки, нужна перевязка.", "medic"),
    (8, "r801", "fire", Status.RESOLVED, 1440, "Запах гари от проектора.", "security"),
]


class Command(BaseCommand):
    help = "Create demo campus, accounts and incidents (all marked as demo data)."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete incidents and emergency data, then recreate demo incidents.")

    def handle(self, *args, reset=False, **options):
        if not (settings.DEBUG or settings.DEMO_MODE or settings.TESTING):
            raise CommandError(
                "Демо-данные не создаются в рабочем режиме. Для демонстрационного стенда задайте DEMO_MODE=1."
            )
        settings.AI_PRIORITY = False
        password = os.environ.get("DEMO_PASSWORD", "qorgau-demo")
        with transaction.atomic():
            building = self._campus()
            users = self._users(password)
            self._qr_codes(building, users["admin"])
            deleted = self._reset() if reset else None
            if reset or not Incident.objects.exists():
                self._incidents(building, users)
                self._history(users)
            device_key = self._devices()
            self._robots()

        if deleted is None and Building.objects.filter(code=LEGACY_DEMO_BUILDING).exists():
            self.stdout.write("Найден старый условный корпус DEMO-A: удалите его командой seed_demo --reset.")
        if deleted is not None:
            self.stdout.write(f"Удалено обращений: {deleted}; режимы ЧС и журнал демо-действий очищены.")
        self.stdout.write(self.style.SUCCESS("Демо-данные готовы."))
        self.stdout.write("Аккаунты сотрудников (пароль: %s):" % password)
        for username, *_rest in USERS:
            self.stdout.write(f"  {username:<11} {users[username].get_role_display()}")
        if device_key:
            self.stdout.write("Ключ демо-устройства для примера клиента ESP32 (показывается один раз):")
            self.stdout.write(f"  {device_key}")

    def _campus(self) -> Building:
        building, _ = Building.objects.update_or_create(code=PLAN.CODE, defaults={**PLAN.BUILDING, "is_demo": True})
        self.zones = {}
        for number in FLOOR_NUMBERS:
            floor, _ = Floor.objects.update_or_create(
                building=building,
                number=number,
                defaults={
                    "plan_width": PLAN.PLAN_WIDTH,
                    "plan_height": PLAN.PLAN_HEIGHT,
                    "outline": PLAN.floor_outline(number),
                    "units_per_metre": PLAN.UNITS_PER_METRE,
                    "site_labels": PLAN.SITE_LABELS,
                },
            )
            for data in PLAN.floor_zones(number):
                key = data.pop("key")
                zone, _ = Zone.objects.update_or_create(floor=floor, name=data.pop("name"), defaults=data)
                self.zones[number, key] = zone
        return building

    def _users(self, password: str) -> dict:
        users = {}
        for username, first, last, role, superuser in USERS:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"first_name": first, "last_name": last, "role": role, "is_superuser": superuser, "is_demo": True},
            )
            if created:
                user.set_password(password)
                user.save()
            users[username] = user
        return users

    def _qr_codes(self, building: Building, admin: User) -> None:
        for number, key, label in PLAN.QR_ZONES:
            zone = self.zones[number, key]
            if not zone.qr_codes.exists():
                QRCode.objects.create(zone=zone, label=label, created_by=admin)

    def _devices(self) -> str | None:
        """Simulated sensors. Returns the key of a newly created example device (shown once)."""
        created_key = None
        for floor_number, zone_key, name, kind in DEMO_DEVICES:
            zone = self.zones[floor_number, zone_key]
            device = Device.objects.filter(name=name).first()
            if device is None:
                device = Device(name=name, kind=kind, zone=zone, is_simulated=True, battery=100)
                key = device.issue_key()
                device.last_seen_at = timezone.now()
                device.save()
                if kind == DeviceKind.ESP32:
                    created_key = key
            elif device.zone_id != zone.pk:
                device.zone = zone
                device.save(update_fields=["zone"])
        return created_key

    def _robots(self) -> None:
        Robot.objects.update_or_create(
            code="robot-1",
            defaults={"name": "Робот-1", "is_simulated": True, "base_zone": self.zones[1, "lobby"]},
        )

    def _history(self, users: dict) -> None:
        """Closed demo incidents over the last two weeks, so analytics has data. Marked as demo."""
        rng = random.Random(360)  # nosec B311 - reproducible demo data, not security
        now = timezone.now()
        zone_keys = [k for k in self.zones if k[1] not in ("entrance", "entrance2")]
        staff = {"medical": users["medic"], "security": users["security"]}
        for n in range(48):
            category = rng.choice(["medical", "medical", "security", "other", "bullying", "fire"])
            zone = self.zones[rng.choice(zone_keys)]
            created_at = now - timedelta(days=rng.uniform(0.5, 14), minutes=rng.uniform(0, 600))
            incident = create_incident(category=category, zone=zone, reporter=users["student"]).incident
            accepted = created_at + timedelta(seconds=rng.uniform(25, 260))
            closed = accepted + timedelta(minutes=rng.uniform(4, 55))
            status = Status.CANCELLED if n % 9 == 0 else Status.RESOLVED
            responder = staff.get(RESPONSIBLE_ROLE[category]) or users["security"]
            Incident.objects.filter(pk=incident.pk).update(
                is_demo=True, created_at=created_at, accepted_at=accepted, closed_at=closed,
                en_route_at=None if status == Status.CANCELLED else accepted + timedelta(seconds=40),
                status=status, assigned_to=responder,
            )
            incident.events.update(created_at=created_at)

    def _reset(self) -> int:
        demo_incidents = Incident.objects.filter(Q(is_demo=True) | Q(zone__floor__building__is_demo=True) | Q(zone__isnull=True))
        count = demo_incidents.count()
        demo_incidents.delete()
        EmergencyEvent.objects.all().delete()
        Reading.objects.filter(device__is_simulated=True).delete()
        DeviceAlert.objects.filter(device__is_simulated=True).delete()
        Robot.objects.filter(is_simulated=True).update(battery=100, returning_since=None, returning_from=None)
        # The schematic demo building used before the IITU plan; its QR codes go with it.
        Building.objects.filter(code=LEGACY_DEMO_BUILDING, is_demo=True).delete()
        AuditLog.objects.filter(Q(actor__is_demo=True) | Q(actor__isnull=True)).delete()
        return count

    def _incidents(self, building: Building, users: dict) -> None:
        now = timezone.now()
        for floor_number, key, category, status, minutes_ago, description, staff in INCIDENTS:
            zone = self.zones[floor_number, key]
            created_at = now - timedelta(minutes=minutes_ago)
            incident = create_incident(
                category=category,
                zone=zone,
                qr_code=zone.qr_codes.first(),
                location_confirmed=True,
                reporter=users["student"],
                description=description,
            ).incident
            incident.is_demo = True
            incident.created_at = created_at
            incident.save(update_fields=["is_demo", "created_at"])
            incident.events.update(created_at=created_at)
            self._advance(incident, status, users.get(staff), created_at, users["dispatcher"])

    def _advance(self, incident: Incident, target: str, staff, created_at, dispatcher) -> None:
        """Write a realistic history directly; demo timestamps lie in the past."""
        steps = {
            Status.NEW: [],
            Status.ACCEPTED: [(Status.ACCEPTED, 1)],
            Status.EN_ROUTE: [(Status.ACCEPTED, 1), (Status.EN_ROUTE, 3)],
            Status.RESOLVED: [(Status.ACCEPTED, 1), (Status.EN_ROUTE, 3), (Status.RESOLVED, 20)],
        }[target]
        previous = Status.NEW
        fields = {"accepted": "accepted_at", "en_route": "en_route_at", "resolved": "closed_at"}
        for status, minutes in steps:
            at = created_at + timedelta(minutes=minutes)
            IncidentEvent.objects.create(
                incident=incident, actor=staff or dispatcher, kind=IncidentEvent.Kind.STATUS,
                from_status=previous, to_status=status, created_at=at,
            )
            setattr(incident, fields[status], at)
            previous = status
        if steps:
            incident.status = target
            incident.assigned_to = staff
            incident.save()
