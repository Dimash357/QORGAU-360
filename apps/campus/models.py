"""Campus structure: buildings, floors, zones and the QR codes placed in them.

Zone geometry (x, y, width, height) is stored in the floor's own coordinate
system (floor.plan_width × floor.plan_height). The map is drawn from these
records, so a real floor plan can replace the demo one by editing data only.
"""

import secrets

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _


class Building(models.Model):
    name = models.CharField(_("название"), max_length=120)
    code = models.CharField(_("код"), max_length=16, unique=True)
    address = models.CharField(_("адрес"), max_length=200, blank=True)
    is_demo = models.BooleanField(_("демонстрационные данные"), default=False)
    is_reconstruction = models.BooleanField(
        _("план реконструирован"),
        default=False,
        help_text=_("Планировка восстановлена по открытым источникам и не является официальным планом здания."),
    )
    plan_sources = models.TextField(_("источники плана"), blank=True)
    plan_attribution = models.CharField(
        _("атрибуция на карте"), max_length=120, blank=True, help_text=_("Обязательная подпись лицензии данных, например © OpenStreetMap.")
    )

    class Meta:
        ordering = ["code"]
        verbose_name = _("корпус")
        verbose_name_plural = _("корпуса")

    def __str__(self):
        return self.name


class Floor(models.Model):
    building = models.ForeignKey(Building, on_delete=models.CASCADE, related_name="floors", verbose_name=_("корпус"))
    number = models.SmallIntegerField(_("номер этажа"))
    name = models.CharField(_("название"), max_length=60, blank=True)
    plan_width = models.PositiveIntegerField(_("ширина плана"), default=1000)
    plan_height = models.PositiveIntegerField(_("высота плана"), default=560)
    outline = models.TextField(
        _("контур здания"), blank=True,
        help_text=_("Точки многоугольника наружных стен в координатах плана: «x,y x,y …»."),
    )
    units_per_metre = models.PositiveSmallIntegerField(
        _("единиц плана на метр"), null=True, blank=True, help_text=_("Для масштабной линейки. Пусто — без масштаба.")
    )
    site_labels = models.JSONField(
        _("подписи окружения"), default=list, blank=True,
        help_text=_("Список {\"text\", \"x\", \"y\", \"rotate\"}: улицы и ориентиры вокруг здания."),
    )

    class Meta:
        ordering = ["building", "number"]
        unique_together = [("building", "number")]
        verbose_name = _("этаж")
        verbose_name_plural = _("этажи")

    def __str__(self):
        return f"{self.building.name}, {self.label}"

    @property
    def label(self) -> str:
        return self.name or _("%(n)s этаж") % {"n": self.number}


class Zone(models.Model):
    class Kind(models.TextChoices):
        ROOM = "room", _("Аудитория")
        LAB = "lab", _("Лаборатория")
        CORRIDOR = "corridor", _("Коридор")
        HALL = "hall", _("Холл")
        STAIRS = "stairs", _("Лестница")
        MEDICAL = "medical", _("Медпункт")
        SECURITY = "security", _("Пост охраны")
        EXIT = "exit", _("Эвакуационный выход")
        SAFE = "safe", _("Безопасная зона")
        SERVICE = "service", _("Служебное помещение")
        ENTRANCE = "entrance", _("Вход в здание")
        ELEVATOR = "elevator", _("Лифт")
        OTHER = "other", _("Другое")

    class Accuracy(models.TextChoices):
        UNSPECIFIED = "", _("Не указано")
        SOURCE = "source", _("Подтверждено источником, положение условное")
        APPROXIMATE = "approximate", _("Предположение, не подтверждено")

    floor = models.ForeignKey(Floor, on_delete=models.CASCADE, related_name="zones", verbose_name=_("этаж"))
    name = models.CharField(_("название"), max_length=120)
    short_label = models.CharField(_("подпись на карте"), max_length=24, blank=True)
    kind = models.CharField(_("тип"), max_length=16, choices=Kind.choices, default=Kind.ROOM)
    x = models.PositiveIntegerField(default=0)
    y = models.PositiveIntegerField(default=0)
    width = models.PositiveIntegerField(_("ширина"), default=100)
    height = models.PositiveIntegerField(_("высота"), default=80)
    shape = models.TextField(
        _("контур зоны"), blank=True,
        help_text=_("Необязательный многоугольник «x,y x,y …». Пусто — прямоугольник x, y, ширина, высота."),
    )
    accuracy = models.CharField(_("достоверность"), max_length=16, choices=Accuracy.choices, blank=True, default="")
    source_note = models.CharField(_("источник"), max_length=300, blank=True)

    class Meta:
        ordering = ["floor", "name"]
        verbose_name = _("зона")
        verbose_name_plural = _("зоны")

    def __str__(self):
        return f"{self.name} · {self.floor}"

    @property
    def full_location(self) -> str:
        return f"{self.floor.building.name}, {self.floor.label}, {self.name}"

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.width // 2, self.y + self.height // 2


def generate_qr_token() -> str:
    return secrets.token_urlsafe(9)


class QRCode(models.Model):
    zone = models.ForeignKey(Zone, on_delete=models.CASCADE, related_name="qr_codes", verbose_name=_("зона"))
    token = models.CharField(_("код"), max_length=32, unique=True, default=generate_qr_token, editable=False)
    label = models.CharField(_("место наклейки"), max_length=120, blank=True)
    is_active = models.BooleanField(_("активен"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    scan_count = models.PositiveIntegerField(_("сканирований"), default=0, editable=False)

    class Meta:
        ordering = ["zone__floor", "zone__name"]
        verbose_name = _("QR-код")
        verbose_name_plural = _("QR-коды")

    def __str__(self):
        return f"QR {self.token} → {self.zone}"

    def get_absolute_url(self) -> str:
        return reverse("incidents:report", kwargs={"token": self.token})

    @property
    def public_url(self) -> str:
        return f"{settings.BASE_URL}{self.get_absolute_url()}"
