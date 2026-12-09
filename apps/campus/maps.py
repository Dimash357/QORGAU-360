"""Prepare floor plan data for the SVG map template.

Nothing here knows about the demo building: everything is derived from
Zone geometry, so a different plan only needs different Zone records.
"""

from dataclasses import dataclass, field

from apps.incidents.models import PRIORITY_ORDER

from .models import Floor, Zone

PIN_SPACING = 44
MAP_PADDING = 16


@dataclass
class MapZone:
    zone: Zone
    has_qr: bool = False
    is_blocked: bool = False
    is_selected: bool = False
    incidents: list = field(default_factory=list)

    @property
    def alert_level(self) -> str:
        """Visual state of the zone: the most urgent of its active incidents."""
        if not self.incidents:
            return ""
        top = min(self.incidents, key=lambda i: PRIORITY_ORDER[i.priority])
        return top.priority

    @property
    def label(self) -> str:
        return self.zone.short_label or self.zone.name

    @property
    def sublabel_lines(self) -> list[tuple[str, int]]:
        """Up to two lines under a short label, e.g. the service behind a room number."""
        zone = self.zone
        if not zone.short_label or zone.height < 70 or zone.kind in ("corridor", "stairs", "elevator", "entrance"):
            return []
        text = zone.name.split(" · ", 1)[-1]
        if text == zone.short_label:
            return []
        limit = max(zone.width // 7, 4)
        lines, current = [], ""
        for word in text.split():
            candidate = f"{current} {word}".strip()
            if len(candidate) <= limit or not current:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
        if len(lines) > 2:
            lines = [lines[0], " ".join(lines[1:])]
        if len(lines[-1]) > limit:
            lines[-1] = lines[-1][: limit - 1].rstrip() + "…"
        return [(line, self.label_y + 19 + 14 * n) for n, line in enumerate(lines)]

    @property
    def accuracy_class(self) -> str:
        return f"zone-acc-{self.zone.accuracy}" if self.zone.accuracy else ""

    @property
    def show_label(self) -> bool:
        return self.zone.width >= 60 and self.zone.height >= 26

    @property
    def is_tall(self) -> bool:
        return self.zone.height >= 80

    @property
    def label_left(self) -> bool:
        """Wide, low areas (corridors) get a left-aligned label so pins stay readable in the middle."""
        return not self.is_tall and self.zone.width >= 200

    @property
    def label_x(self) -> int:
        return self.zone.x + 14 if self.label_left else self.zone.x + self.zone.width // 2

    @property
    def label_y(self) -> int:
        if self.is_tall:
            return self.zone.y + 28
        return self.zone.y + self.zone.height // 2 + 5


    @property
    def center_x(self) -> int:
        return self.zone.center[0]

    @property
    def center_y(self) -> int:
        return self.zone.center[1]

    @property
    def qr_x(self) -> int:
        return self.zone.x + self.zone.width - 22

    @property
    def qr_y(self) -> int:
        return self.zone.y + 8


@dataclass
class MapPin:
    incident: object
    x: int
    y: int


def search_index(building=None) -> list[dict]:
    """Every named zone of the campus, for the "find a room" box of the map."""
    zones = Zone.objects.select_related("floor").exclude(kind=Zone.Kind.ENTRANCE).order_by("floor__number", "name")
    if building is not None:
        zones = zones.filter(floor__building=building)
    return [
        {"pk": z.pk, "name": z.name, "floor_id": z.floor_id, "floor_label": z.floor.label}
        for z in zones
    ]


@dataclass
class MapDevice:
    device: object
    x: int
    y: int

    @property
    def letter(self) -> str:
        return {"vibration": "V", "smoke": "S", "temperature": "T", "sos": "!", "esp32": "E"}.get(self.device.kind, "?")


def place_devices(devices, zones_by_id) -> list[MapDevice]:
    """Sensors sit in the lower-left corner of their zone, side by side."""
    placed, per_zone = [], {}
    for device in devices:
        zone = zones_by_id.get(device.zone_id)
        if zone is None:
            continue
        n = per_zone.get(zone.pk, 0)
        per_zone[zone.pk] = n + 1
        placed.append(MapDevice(device=device, x=zone.x + 16 + n * 24, y=zone.y + zone.height - 16))
    return placed


def build_floor_map(floor: Floor, incidents=(), blocked_zone_ids=(), selected_zone_id=None, qr_zone_ids=None,
                    devices=None, robots=None) -> dict:
    zones = list(floor.zones.all())
    if qr_zone_ids is None:
        qr_zone_ids = set(
            Zone.objects.filter(floor=floor, qr_codes__is_active=True).values_list("id", flat=True)
        )
    map_zones = {
        z.pk: MapZone(
            zone=z,
            has_qr=z.pk in qr_zone_ids,
            is_blocked=z.pk in set(blocked_zone_ids),
            is_selected=z.pk == selected_zone_id,
        )
        for z in zones
    }
    pins = []
    for incident in incidents:
        map_zone = map_zones.get(incident.zone_id)
        if map_zone is None:
            continue
        map_zone.incidents.append(incident)

    for map_zone in map_zones.values():
        count = len(map_zone.incidents)
        if not count:
            continue
        cx, cy = map_zone.zone.center
        if map_zone.is_tall:
            cy += 10
        start = cx - (count - 1) * PIN_SPACING // 2
        ordered = sorted(map_zone.incidents, key=lambda i: PRIORITY_ORDER[i.priority])
        pins.extend(MapPin(incident=i, x=start + n * PIN_SPACING, y=cy) for n, i in enumerate(ordered))

    # Draw large areas (corridors, halls) first so rooms stay on top.
    # Entrances sit on the outer wall, so they are drawn over it.
    ordered_zones = sorted(map_zones.values(), key=lambda mz: mz.zone.kind not in ("corridor", "hall", "other"))
    return {
        "floor": floor,
        "building": floor.building,
        "zones": [mz for mz in ordered_zones if mz.zone.kind != Zone.Kind.ENTRANCE],
        "overlay_zones": [mz for mz in ordered_zones if mz.zone.kind == Zone.Kind.ENTRANCE],
        "pins": pins,
        "viewbox": _viewbox(floor, zones),
        "outline": floor.outline,
        "site_labels": floor.site_labels or [],
        "scale": _scale_bar(floor),
        "north": {"x": floor.plan_width - 44, "y": 44} if floor.outline else None,
        "devices": place_devices(devices, {z.pk: z for z in zones}) if devices is not None else None,
        "robots": robots,
    }


def _scale_bar(floor: Floor) -> dict | None:
    """A 10-metre bar in the bottom-left corner of plans drawn to scale."""
    if not floor.units_per_metre:
        return None
    length = floor.units_per_metre * 10
    x, y = 24, floor.plan_height - 28
    return {
        "x": x, "y": y, "text_y": y - 8, "length": length, "half_length": length // 2,
        "half": x + length // 2, "end": x + length, "label": "10 м",
    }


def _viewbox(floor: Floor, zones: list[Zone]) -> str:
    """Fit the drawing to the zones, falling back to the full plan size.

    Plans with a building outline are drawn whole, with their surroundings.
    """
    if not zones or floor.outline:
        return f"0 0 {floor.plan_width} {floor.plan_height}"
    left = min(z.x for z in zones) - MAP_PADDING
    top = min(z.y for z in zones) - MAP_PADDING
    right = max(z.x + z.width for z in zones) + MAP_PADDING
    bottom = max(z.y + z.height for z in zones) + MAP_PADDING
    return f"{left} {top} {right - left} {bottom - top}"
