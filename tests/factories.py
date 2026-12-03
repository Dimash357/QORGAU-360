from django.test import Client

from apps.accounts.models import Role, User
from apps.campus.models import Building, Floor, QRCode, Zone
from apps.incidents.services import create_incident

PASSWORD = "test-password-123"


def make_campus():
    building = Building.objects.create(name="Тестовый корпус", code="T")
    floor = Floor.objects.create(building=building, number=1)
    room = Zone.objects.create(floor=floor, name="Аудитория 101", kind=Zone.Kind.ROOM, x=10, y=10, width=100, height=100)
    corridor = Zone.objects.create(floor=floor, name="Коридор", kind=Zone.Kind.CORRIDOR, x=10, y=120, width=300, height=40)
    qr = QRCode.objects.create(zone=room)
    return {"building": building, "floor": floor, "room": room, "corridor": corridor, "qr": qr}


def make_user(username: str, role: str = Role.DISPATCHER, **extra) -> User:
    user = User(username=username, role=role, first_name=username.title(), **extra)
    user.set_password(PASSWORD)
    user.save()
    return user


def login(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def make_incident(zone, category="medical", **kwargs):
    return create_incident(category=category, zone=zone, **kwargs).incident


def report_payload(client: Client, url: str, **data) -> dict:
    """GET the form first so the browser session holds a submission key, like a real visit."""
    if "_auth_user_id" not in client.session:
        student = User.objects.filter(username="reporter").first() or make_user("reporter", Role.STUDENT, last_name="Тестов")
        client.force_login(student)
    response = client.get(url)
    key = response.context["form"]["submission_key"].value()
    payload = {"category": "medical", "submission_key": str(key), "website": ""}
    payload.update(data)
    return payload


class CleanCacheMixin:
    """Rate limit counters live in the cache; start every test from zero."""

    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        super().setUp()
