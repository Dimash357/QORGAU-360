from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role
from apps.campus.maps import build_floor_map
from apps.campus.models import Building, Floor, QRCode, Zone
from apps.campus.plans import iitu
from apps.incidents.models import Incident

from .factories import CleanCacheMixin, login, make_campus, make_incident, make_user


def seed(*args):
    call_command("seed_demo", *args, stdout=StringIO())


class IITUPlanSeedTests(CleanCacheMixin, TestCase):
    def test_seed_builds_reconstructed_iitu_building(self):
        seed()
        building = Building.objects.get(code=iitu.CODE)
        self.assertTrue(building.is_reconstruction)
        self.assertIn("OpenStreetMap", building.plan_sources)
        self.assertEqual(building.floors.count(), 10)
        for floor in building.floors.all():
            self.assertTrue(floor.outline, floor)
            self.assertEqual(floor.units_per_metre, iitu.UNITS_PER_METRE)
            for zone in floor.zones.all():
                self.assertIn(zone.accuracy, {Zone.Accuracy.SOURCE, Zone.Accuracy.APPROXIMATE}, zone)
                self.assertTrue(zone.source_note, zone)
                self.assertLessEqual(zone.x + zone.width, floor.plan_width, zone)
                self.assertLessEqual(zone.y + zone.height, floor.plan_height, zone)

        # Rooms published by the university keep their number and floor.
        for number, name in [(1, "Каб. 104"), (1, "Каб. 108"), (3, "Каб. 313"), (4, "Каб. 400"), (8, "Каб. 801")]:
            zone = Zone.objects.get(floor__building=building, floor__number=number, name__startswith=name)
            self.assertEqual(zone.accuracy, Zone.Accuracy.SOURCE)
        # The inner layout is a guess and is marked as such; nothing is labelled as an evacuation route.
        self.assertFalse(
            Zone.objects.filter(floor__building=building, kind__in=[Zone.Kind.CORRIDOR, Zone.Kind.STAIRS])
            .exclude(accuracy=Zone.Accuracy.APPROXIMATE).exists()
        )
        self.assertFalse(Zone.objects.filter(floor__building=building, kind__in=[Zone.Kind.EXIT, Zone.Kind.SAFE]).exists())
        self.assertEqual(QRCode.objects.filter(zone__floor__building=building).count(), len(iitu.QR_ZONES))
        # 6 scenario incidents plus 48 closed ones for analytics; every one is marked as demo data.
        incidents = Incident.objects.filter(zone__floor__building=building)
        self.assertEqual(incidents.count(), 6 + 48)
        self.assertFalse(incidents.filter(is_demo=False).exists())

    def test_reseed_keeps_qr_tokens_and_removes_legacy_demo_building(self):
        legacy = Building.objects.create(name="Главный корпус (демо)", code="DEMO-A", is_demo=True)
        Floor.objects.create(building=legacy, number=1)
        seed()
        tokens = set(QRCode.objects.values_list("token", flat=True))
        seed("--reset")
        self.assertEqual(set(QRCode.objects.values_list("token", flat=True)), tokens)
        self.assertFalse(Building.objects.filter(code="DEMO-A").exists())
        self.assertEqual(Zone.objects.filter(floor__building__code=iitu.CODE).count(),
                         sum(len(iitu.floor_zones(n)) for n in range(1, 11)))


class PlanRenderingTests(CleanCacheMixin, TestCase):
    def setUp(self):
        super().setUp()
        seed()
        self.floor = Floor.objects.get(building__code=iitu.CODE, number=1)
        self.dispatcher = make_user("dispatcher-x", Role.DISPATCHER)

    def test_floor_map_with_outline(self):
        lobby = Zone.objects.get(floor=self.floor, name="Вестибюль")
        floor_map = build_floor_map(self.floor, incidents=[make_incident(lobby)])
        self.assertEqual(floor_map["viewbox"], f"0 0 {iitu.PLAN_WIDTH} {iitu.PLAN_HEIGHT}")
        self.assertEqual(floor_map["scale"]["length"], 10 * iitu.UNITS_PER_METRE)
        self.assertEqual({mz.zone.kind for mz in floor_map["overlay_zones"]}, {Zone.Kind.ENTRANCE})
        self.assertNotIn(Zone.Kind.ENTRANCE, {mz.zone.kind for mz in floor_map["zones"]})
        self.assertEqual(len(floor_map["pins"]), 1)
        room = next(mz for mz in floor_map["zones"] if mz.zone.short_label == "108")
        self.assertEqual([line for line, _ in room.sublabel_lines], ["Отдел по работе со", "студентами"])

    def test_dashboard_shows_plan_and_disclaimer(self):
        response = login(self.dispatcher).get(reverse("incidents:dashboard") + f"?floor={self.floor.pk}")
        self.assertContains(response, 'class="building-wall"')
        self.assertContains(response, "zone-acc-approximate")
        self.assertContains(response, "zone-acc-source")
        self.assertContains(response, "Не используйте её для эвакуации")
        self.assertNotContains(response, "Демонстрационный план")

    def test_plain_campus_keeps_rectangle_map(self):
        campus = make_campus()
        floor_map = build_floor_map(campus["floor"])
        self.assertIsNone(floor_map["scale"])
        self.assertFalse(floor_map["outline"])
        self.assertTrue(floor_map["viewbox"].startswith("-6 -6 "))
        html = login(make_user("admin-x", Role.ADMIN)).get(reverse("campus:floor", kwargs={"pk": campus["floor"].pk}))
        self.assertNotContains(html, "building-wall")
        self.assertNotContains(html, "map-source")
