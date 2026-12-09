from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, User
from apps.campus.maps import search_index
from apps.campus.models import Building, Zone

from .factories import CleanCacheMixin, login, make_user


class InteractiveMapTests(CleanCacheMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)

    def test_search_index_covers_all_floors_without_entrances(self):
        building = Building.objects.get(code="IITU-M34")
        index = search_index(building)
        floors = {item["floor_label"] for item in index}
        self.assertGreaterEqual(len(floors), 10)
        self.assertTrue(any(item["name"] == "Библиотека" for item in index))
        entrance_ids = set(Zone.objects.filter(kind=Zone.Kind.ENTRANCE).values_list("pk", flat=True))
        self.assertFalse(entrance_ids & {item["pk"] for item in index})

    def test_dashboard_map_has_tools_search_and_zone_centres(self):
        response = login(User.objects.get(username="dispatcher")).get(reverse("incidents:dashboard"))
        self.assertContains(response, "data-map-tools")
        self.assertContains(response, 'data-map-zoom="in"')
        self.assertContains(response, 'data-map-layer="qr"')
        self.assertContains(response, "Библиотека · 5 этаж")
        self.assertContains(response, "data-cx=")
        # The reconstruction is never presented as an evacuation plan.
        self.assertContains(response, "не план эвакуации")

    def test_live_feed_keeps_map_tools(self):
        response = login(User.objects.get(username="dispatcher")).get(reverse("incidents:feed"))
        self.assertContains(response, "data-map-tools")
