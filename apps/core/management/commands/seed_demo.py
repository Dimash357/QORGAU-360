"""Fill the database with clearly marked demo data.

    python manage.py seed_demo            # create what is missing
    python manage.py seed_demo --reset    # wipe incidents/emergency data, recreate demo incidents

Campus structure and QR tokens survive --reset, so printed demo QR codes keep working.
"""

import os
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.campus.models import Building, Floor, QRCode, Zone
from apps.core.models import AuditLog
from apps.emergency.models import EmergencyEvent
from apps.incidents.models import Incident, IncidentEvent, Status
from apps.incidents.services import create_incident

BUILDING = {
    "code": "DEMO-A",
    "name": "Главный корпус (демо)",
    "address": "Демонстрационный план, не является реальной планировкой МУИТ",
}

PLAN_WIDTH, PLAN_HEIGHT = 1000, 640

# Shared skeleton of every floor: corridor, stairwells, corner service rooms.
COMMON_ZONES = [
    ("Коридор {n} этажа", "", "corridor", (120, 250, 760, 60)),
    ("Лестница «Запад»", "Лестница", "stairs", (40, 200, 80, 160)),
    ("Лестница «Восток»", "Лестница", "stairs", (880, 200, 80, 160)),
    ("Санузел (запад)", "WC", "service", (40, 40, 80, 160)),
    ("Санузел (восток)", "WC", "service", (880, 40, 80, 160)),
    ("Техническое помещение {n}-З", "Тех.", "service", (40, 360, 80, 160)),
    ("Техническое помещение {n}-В", "Тех.", "service", (880, 360, 80, 160)),
]

FLOORS = {
    1: [
        ("Аудитория 101", "101", "room", (120, 40, 180, 210)),
        ("Аудитория 102", "102", "room", (300, 40, 180, 210)),
        ("Столовая", "", "room", (480, 40, 220, 210)),
        ("Аудитория 103", "103", "room", (700, 40, 180, 210)),
        ("Медицинский пункт", "Медпункт", "medical", (120, 310, 150, 210)),
        ("Пост охраны", "Охрана", "security", (270, 310, 130, 210)),
        ("Вестибюль", "", "hall", (400, 310, 200, 210)),
        ("Гардероб", "", "service", (600, 310, 110, 210)),
        ("Аудитория 104", "104", "room", (710, 310, 170, 210)),
        ("Главный выход", "Выход", "exit", (450, 520, 100, 30)),
        ("Запасной выход «Запад»", "", "exit", (10, 255, 30, 50)),
        ("Запасной выход «Восток»", "", "exit", (960, 255, 30, 50)),
        ("Точка сбора — площадь у главного входа", "Точка сбора", "safe", (330, 572, 340, 56)),
    ],
    2: [
        ("Аудитория 201", "201", "room", (120, 40, 190, 210)),
        ("Аудитория 202", "202", "room", (310, 40, 190, 210)),
        ("Аудитория 203", "203", "room", (500, 40, 190, 210)),
        ("Аудитория 204", "204", "room", (690, 40, 190, 210)),
        ("Читальный зал", "", "room", (120, 310, 300, 210)),
        ("Аудитория 205", "205", "room", (420, 310, 150, 210)),
        ("Коворкинг", "", "room", (570, 310, 140, 210)),
        ("Аудитория 206", "206", "room", (710, 310, 170, 210)),
        ("Наружная эвакуационная лестница", "", "exit", (960, 255, 30, 50)),
    ],
    3: [
        ("Лаборатория 301 · Сети", "301", "lab", (120, 40, 190, 210)),
        ("Лаборатория 302 · Кибербезопасность", "302", "lab", (310, 40, 190, 210)),
        ("Лекционный зал 303", "303", "room", (500, 40, 380, 210)),
        ("Лаборатория 304 · Робототехника", "304", "lab", (120, 310, 240, 210)),
        ("Деканат", "", "service", (360, 310, 170, 210)),
        ("Аудитория 305", "305", "room", (530, 310, 170, 210)),
        ("Аудитория 306", "306", "room", (700, 310, 180, 210)),
        ("Наружная эвакуационная лестница", "", "exit", (960, 255, 30, 50)),
    ],
}

QR_ZONES = [
    (1, "Вестибюль", "У турникетов"),
    (1, "Столовая", "У кассы"),
    (1, "Аудитория 101", "У двери"),
    (1, "Коридор 1 этажа", "Напротив поста охраны"),
    (2, "Аудитория 201", "У двери"),
    (2, "Аудитория 203", "У двери"),
    (2, "Читальный зал", "Стойка выдачи книг"),
    (2, "Коворкинг", "У входа"),
    (2, "Коридор 2 этажа", "У лестницы «Запад»"),
    (3, "Лаборатория 302 · Кибербезопасность", "У двери"),
    (3, "Лекционный зал 303", "Задний вход"),
    (3, "Коридор 3 этажа", "У лифта"),
]

USERS = [
    ("admin", "Администратор", "Демо", Role.ADMIN, True),
    ("dispatcher", "Айжан", "Нурланова", Role.DISPATCHER, False),
    ("security", "Ерлан", "Жумабаев", Role.SECURITY, False),
    ("security2", "Марат", "Ахметов", Role.SECURITY, False),
    ("medic", "Динара", "Касымова", Role.MEDICAL, False),
    ("student", "Алия", "Серикова", Role.STUDENT, False),
    ("police", "Нурлан", "Сейтов", Role.POLICE, False),
]

# floor, zone, category, final status, minutes ago, description, staff username
INCIDENTS = [
    (1, "Столовая", "medical", Status.NEW, 1, "Студенту стало плохо у кассы, сидит на полу.", None),
    (2, "Коворкинг", "other", Status.NEW, 6, "Протекает потолок над розетками.", None),
    (3, "Лаборатория 302 · Кибербезопасность", "security", Status.EN_ROUTE, 14, "Посторонний пытается войти в лабораторию.", "security"),
    (2, "Читальный зал", "bullying", Status.ACCEPTED, 25, "Группа студентов преследует первокурсника.", "security2"),
    (1, "Аудитория 101", "medical", Status.RESOLVED, 180, "Порез руки, нужна перевязка.", "medic"),
    (3, "Лекционный зал 303", "fire", Status.RESOLVED, 1440, "Запах гари от проектора.", "security"),
]


class Command(BaseCommand):
    help = "Create demo campus, accounts and incidents (all marked as demo data)."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete incidents and emergency data, then recreate demo incidents.")

    def handle(self, *args, reset=False, **options):
        settings.AI_PRIORITY = False
        password = os.environ.get("DEMO_PASSWORD", "qorgau-demo")
        with transaction.atomic():
            building = self._campus()
            users = self._users(password)
            self._qr_codes(building, users["admin"])
            deleted = self._reset() if reset else None
            if reset or not Incident.objects.exists():
                self._incidents(building, users)

        if deleted is not None:
            self.stdout.write(f"Удалено обращений: {deleted}; режимы ЧС и журнал демо-действий очищены.")
        self.stdout.write(self.style.SUCCESS("Демо-данные готовы."))
        self.stdout.write("Аккаунты сотрудников (пароль: %s):" % password)
        for username, *_rest in USERS:
            self.stdout.write(f"  {username:<11} {users[username].get_role_display()}")

    def _campus(self) -> Building:
        building, _ = Building.objects.get_or_create(code=BUILDING["code"], defaults={**BUILDING, "is_demo": True})
        for number, zones in FLOORS.items():
            floor, _ = Floor.objects.get_or_create(
                building=building, number=number, defaults={"plan_width": PLAN_WIDTH, "plan_height": PLAN_HEIGHT}
            )
            for name, short, kind, (x, y, w, h) in [*COMMON_ZONES, *zones]:
                Zone.objects.get_or_create(
                    floor=floor,
                    name=name.format(n=number),
                    defaults={"short_label": short, "kind": kind, "x": x, "y": y, "width": w, "height": h},
                )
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
        for number, zone_name, label in QR_ZONES:
            zone = Zone.objects.get(floor__building=building, floor__number=number, name=zone_name)
            if not zone.qr_codes.exists():
                QRCode.objects.create(zone=zone, label=label, created_by=admin)

    def _reset(self) -> int:
        demo_incidents = Incident.objects.filter(Q(is_demo=True) | Q(zone__floor__building__is_demo=True) | Q(zone__isnull=True))
        count = demo_incidents.count()
        demo_incidents.delete()
        EmergencyEvent.objects.all().delete()
        AuditLog.objects.filter(Q(actor__is_demo=True) | Q(actor__isnull=True)).delete()
        return count

    def _incidents(self, building: Building, users: dict) -> None:
        now = timezone.now()
        for floor_number, zone_name, category, status, minutes_ago, description, staff in INCIDENTS:
            zone = Zone.objects.get(floor__building=building, floor__number=floor_number, name=zone_name)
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
