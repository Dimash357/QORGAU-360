"""Main building of the International IT University (IITU / МУИТ), Almaty.

The plan is a reconstruction from open sources, NOT an official floor plan:

* Building outline: OpenStreetMap ways 1245991453 (ул. Манаса 34/1, 10 этажей)
  and 1245991454 (ул. Жандосова 8А, одноэтажная часть), © OpenStreetMap
  contributors, ODbL. Coordinates were projected to metres around
  43.2350 N, 76.9095 E; north is up.
* Number of floors and entrance points: 2GIS, building 9430047375063862.
* Room numbers and floors of university services: iitu.edu.kz/ru/contacts/
  and the 2GIS listing of organisations inside the building.

What was NOT found in any open source: the internal layout (corridors,
stairs, lifts, the position of rooms on a floor). Those zones are marked
``Accuracy.APPROXIMATE``; rooms whose number and floor are confirmed but whose
position is not are marked ``Accuracy.SOURCE``. Areas without zones are drawn
hatched as "no data". The plan must not be used for evacuation guidance.

All geometry below is in metres (x to the east, y to the north) and is
converted to plan units by ``to_plan``.
"""

from apps.campus.models import Zone

CODE = "IITU-M34"

BUILDING = {
    "code": CODE,
    "name": "МУИТ (IITU), главный корпус",
    "address": "Алматы, ул. Манаса, 34/1 (угол ул. Жандосова)",
    "is_reconstruction": True,
    "plan_attribution": "Контур здания © участники OpenStreetMap (ODbL)",
    "plan_sources": (
        "Контур здания — OpenStreetMap, объекты way/1245991453 (Манаса 34/1, 10 этажей) и "
        "way/1245991454 (Жандосова 8А, 1 этаж); © участники OpenStreetMap, лицензия ODbL.\n"
        "Этажность и точки входа — 2GIS, здание «улица Манаса, 34/1 / Ораза Жандосова улица, 8а».\n"
        "Номера кабинетов и этажи служб — официальный сайт iitu.edu.kz, раздел «Контакты»; "
        "бизнес-школа MBA IITU — карточка 2GIS.\n"
        "Внутренняя планировка (коридоры, лестницы, лифты, расположение кабинетов) в открытых "
        "источниках не найдена и показана условно."
    ),
}

ORIGIN_X, ORIGIN_Y = 5.0, 26.0  # metres: top-left corner of the plan
UNITS_PER_METRE = 20
PLAN_WIDTH = int((50 - ORIGIN_X) * UNITS_PER_METRE)  # 900
PLAN_HEIGHT = int((ORIGIN_Y - (-22)) * UNITS_PER_METRE)  # 960


def to_plan(x: float, y: float) -> tuple[int, int]:
    return round((x - ORIGIN_X) * UNITS_PER_METRE), round((ORIGIN_Y - y) * UNITS_PER_METRE)


def points(coords) -> str:
    return " ".join("%d,%d" % to_plan(x, y) for x, y in coords)


def rect(x0: float, y0: float, x1: float, y1: float) -> dict:
    left, top = to_plan(x0, y1)
    right, bottom = to_plan(x1, y0)
    return {"x": left, "y": top, "width": right - left, "height": bottom - top}


# OpenStreetMap way 1245991453, the 10-storey part (metres).
TOWER = [
    (32.2, 20.7), (33.1, 12.5), (31.0, 10.0), (23.1, 0.9), (19.9, -2.8), (11.4, -3.7),
    (12.8, -16.5), (32.4, -14.5), (44.8, -13.3), (44.0, -2.3), (41.2, 21.6),
]
# OpenStreetMap way 1245991454, the one-storey part on the corner (metres).
ANNEX = [
    (31.0, 10.0), (27.0, 14.1), (29.6, 17.2), (27.8, 18.8), (25.2, 20.3), (22.1, 21.1),
    (18.9, 21.0), (15.9, 19.8), (13.5, 17.8), (11.8, 15.1), (11.0, 12.0), (11.2, 8.8),
    (12.5, 5.9), (14.2, 3.8), (16.0, 2.2), (18.3, 5.0), (23.1, 0.9),
]
# Ground floor: both ways share the edge (23.1, 0.9)–(31.0, 10.0).
GROUND = [TOWER[0], TOWER[1], *ANNEX, *TOWER[4:]]

SITE_LABELS = [
    {"text": "к ул. Жандосова, ≈25 м", "x": 450, "y": 40, "rotate": 0},
    {"text": "к ул. Манаса, ≈35 м", "x": 60, "y": 620, "rotate": -90},
]

SRC_CONTACTS = "iitu.edu.kz/ru/contacts — "
POSITION_NOTE = " Положение на плане условное."
CORE_NOTE = "В открытых источниках не найдено, расположение предположено."

A = Zone.Accuracy.APPROXIMATE
S = Zone.Accuracy.SOURCE
K = Zone.Kind

# Lifts, stairs and corridor: assumed to be stacked on every floor.
CORE = [
    ("lifts", "Лифты", "Лифты", K.ELEVATOR, A, rect(33.5, 6.5, 37.0, 12.5), None,
     CORE_NOTE + " Наличие лифтов упоминается в отзывах 2GIS."),
    ("stairs", "Лестница", "Лестница", K.STAIRS, A, rect(37.5, 2.5, 41.5, 12.5), None, CORE_NOTE),
    ("corridor", "Коридор {n} этажа", "Коридор", K.CORRIDOR, A, rect(13.5, -10.0, 44.0, -7.5),
     [(13.5, -7.5), (33.5, -7.5), (33.5, 6.5), (37.0, 6.5), (37.0, -7.5), (44.0, -7.5),
      (44.0, -10.0), (13.5, -10.0)], CORE_NOTE),
]

ROW = [rect(13.5, -14.0, 21.5, -10.0), rect(21.5, -14.0, 29.5, -10.0), rect(29.5, -14.0, 37.5, -10.0)]

# key, name, map label, kind, accuracy, geometry, polygon (metres) or None, source note
FLOORS = {
    1: [
        ("entrance", "Главный вход", "Вход", K.ENTRANCE, S, rect(29.0, 18.8, 32.6, 20.8), None,
         "2GIS: основной вход здания, со стороны ул. Жандосова. Точность ±5 м."),
        ("entrance2", "Второй вход", "Вход 2", K.ENTRANCE, S, rect(35.0, 20.1, 38.6, 22.1), None,
         "2GIS: дополнительный вход, со стороны ул. Жандосова. Точность ±5 м."),
        ("lobby", "Вестибюль", "Вестибюль", K.HALL, A, rect(33.5, 13.0, 41.0, 20.0), None,
         "Предположение: зона за входами, размеры условные."),
        ("annex", "Одноэтажная часть (Жандосова, 8А)", "Корпус 8А", K.OTHER, A, rect(12.5, 6.0, 26.0, 18.0),
         ANNEX, "Контур — OpenStreetMap way/1245991454. Назначение помещений не подтверждено."),
        ("r104", "Каб. 104 · Карьерный центр", "104", K.ROOM, S, ROW[0], None,
         SRC_CONTACTS + "Career Center, каб. 104." + POSITION_NOTE),
        ("r106", "Каб. 106 · Бизнес-школа MBA IITU", "106", K.ROOM, S, ROW[1], None,
         "2GIS — «МВА IITU, бизнес-школа», 106 офис, 1 этаж." + POSITION_NOTE),
        ("r108", "Каб. 108 · Отдел по работе со студентами", "108", K.ROOM, S, ROW[2], None,
         SRC_CONTACTS + "отдел по работе со студентами и общежитие, каб. 108." + POSITION_NOTE),
    ],
    2: [],
    3: [
        ("r309", "Каб. 309 · Деканат ФИИКиТ", "309", K.SERVICE, S, ROW[0], None,
         SRC_CONTACTS + "факультет ИИ, кибербезопасности и телекоммуникаций, 3 этаж, каб. 309." + POSITION_NOTE),
        ("r312", "Каб. 312 · Деканат ФЦТКИБ", "312", K.SERVICE, S, ROW[1], None,
         SRC_CONTACTS + "факультет цифровых технологий, креативных индустрий и бизнеса, 3 этаж, каб. 312."
         + POSITION_NOTE),
        ("r313", "Каб. 313 · Регистрационный офис", "313", K.SERVICE, S, ROW[2], None,
         SRC_CONTACTS + "регистрационный офис, каб. 313." + POSITION_NOTE),
    ],
    4: [
        ("r400", "Каб. 400 · StudSupport и IT Support", "400", K.SERVICE, S, ROW[0], None,
         SRC_CONTACTS + "StudSupport и IT Support, каб. 400." + POSITION_NOTE),
        ("admission", "Приёмная комиссия", "Приёмная", K.SERVICE, S, ROW[1], None,
         SRC_CONTACTS + "приёмная комиссия, 4 этаж (номер кабинета не указан)." + POSITION_NOTE),
    ],
    5: [
        ("library", "Библиотека", "Библиотека", K.ROOM, S, rect(13.5, -14.0, 29.5, -10.0), None,
         SRC_CONTACTS + "библиотека, 5 этаж. Площадь и расположение неизвестны."),
    ],
    6: [
        ("r614", "Каб. 614 · Психологическая служба", "614", K.SERVICE, S, ROW[0], None,
         SRC_CONTACTS + "психологическая служба, главный корпус, каб. 614." + POSITION_NOTE),
    ],
    7: [],
    8: [
        ("r801", "Каб. 801 · Отдел международного сотрудничества", "801", K.SERVICE, S, ROW[0], None,
         SRC_CONTACTS + "отдел международного сотрудничества, каб. 801." + POSITION_NOTE),
    ],
    9: [],
    10: [
        ("finance", "Финансовый департамент", "Финансы", K.SERVICE, S, ROW[0], None,
         SRC_CONTACTS + "финансовый департамент, 10 этаж (номер кабинета не указан)." + POSITION_NOTE),
    ],
}

# floor, zone key, sticker position
QR_ZONES = [
    (1, "lobby", "У входа"),
    (1, "corridor", "У лифтов"),
    (1, "r104", "У двери"),
    (1, "r108", "У двери"),
    (3, "corridor", "У лестницы"),
    (3, "r313", "У окна выдачи справок"),
    (4, "r400", "У двери"),
    (4, "admission", "У стойки"),
    (5, "library", "Стойка выдачи книг"),
    (6, "corridor", "У лифтов"),
    (8, "r801", "У двери"),
    (10, "finance", "У кассы"),
]


def floor_zones(number: int) -> list[dict]:
    """Zone field values for one floor, core first."""
    result = []
    for key, name, label, kind, accuracy, geometry, polygon, note in [*CORE, *FLOORS[number]]:
        result.append({
            "key": key,
            "name": name.format(n=number),
            "short_label": label,
            "kind": kind,
            "accuracy": accuracy,
            "shape": points(polygon) if polygon else "",
            "source_note": note,
            **geometry,
        })
    return result


def floor_outline(number: int) -> str:
    return points(GROUND if number == 1 else TOWER)
