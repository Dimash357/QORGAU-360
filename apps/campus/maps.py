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


def build_floor_map(floor: Floor, incidents=(), blocked_zone_ids=(), selected_zone_id=None, qr_zone_ids=None) -> dict:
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
    ordered_zones = sorted(map_zones.values(), key=lambda mz: mz.zone.kind not in ("corridor", "hall"))
    return {
        "floor": floor,
        "zones": ordered_zones,
        "pins": pins,
        "viewbox": _viewbox(floor, zones),
    }


def _viewbox(floor: Floor, zones: list[Zone]) -> str:
    """Fit the drawing to the zones, falling back to the full plan size."""
    if not zones:
        return f"0 0 {floor.plan_width} {floor.plan_height}"
    left = min(z.x for z in zones) - MAP_PADDING
    top = min(z.y for z in zones) - MAP_PADDING
    right = max(z.x + z.width for z in zones) + MAP_PADDING
    bottom = max(z.y + z.height for z in zones) + MAP_PADDING
    return f"{left} {top} {right - left} {bottom - top}"
