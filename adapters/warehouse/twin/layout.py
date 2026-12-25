"""The simulated warehouse: six zones in a 3 by 2 grid, their racks and bins, and the keyword rules (D-044, D-056).

System 1 has no locations and no product categories, so all of this is made up and declared as such in the README.
Sizes are in map units.
"""

from dataclasses import dataclass

from adapters.warehouse.twin.mapping import DEFAULT_CATEGORY, CategoryRule

DISPATCH = "dispatch"

ZONE_SIZE = 380
GAP = 20
COLUMNS = 3
RACKS_PER_ZONE = 4
BINS_PER_RACK = 6
BIN_CAPACITY = 100


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True)
class BinLayout:
    name: str
    box: Box
    capacity: int = BIN_CAPACITY


@dataclass(frozen=True)
class RackLayout:
    name: str
    box: Box
    bins: tuple[BinLayout, ...]


@dataclass(frozen=True)
class ZoneLayout:
    name: str
    category: str
    box: Box
    racks: tuple[RackLayout, ...]


def _rack(zone: Box, code: str, number: int) -> RackLayout:
    # 45 units at the top of the zone stay free for its name.
    box = Box(x=zone.x + 15 + 90 * (number - 1), y=zone.y + 45, w=80, h=320)
    name = f"{code}-{number}"
    items = tuple(
        BinLayout(name=f"{name}-{level}", box=Box(x=box.x + 4, y=box.y + 4 + 52 * (level - 1), w=72, h=48))
        for level in range(1, BINS_PER_RACK + 1)
    )
    return RackLayout(name=name, box=box, bins=items)


def _zone(index: int, name: str, category: str, code: str) -> ZoneLayout:
    row, column = divmod(index, COLUMNS)
    step = ZONE_SIZE + GAP
    box = Box(x=GAP + column * step, y=GAP + row * step, w=ZONE_SIZE, h=ZONE_SIZE)
    # Nothing is stored in Dispatch: orders only leave from there.
    numbers = () if category == DISPATCH else range(1, RACKS_PER_ZONE + 1)
    return ZoneLayout(name=name, category=category, box=box, racks=tuple(_rack(box, code, n) for n in numbers))


LAYOUT = tuple(
    _zone(index, *zone)
    for index, zone in enumerate(
        [
            ("Fresh", "fresh", "FR"),
            ("Dairy chilled", "dairy_chilled", "DA"),
            ("Ambient", DEFAULT_CATEGORY, "AM"),
            ("Household", "household", "HH"),
            ("Beverages heavy", "beverages_heavy", "BE"),
            ("Dispatch", DISPATCH, "DI"),
        ]
    )
)

_KEYWORDS = {
    # watermelon: longer than "water", so it does not go to Beverages.
    "fresh": ("apple", "banana", "tomato", "potato", "salad", "bread", "watermelon"),
    "dairy_chilled": ("milk", "yogurt", "cheese", "butter", "cream"),
    "beverages_heavy": ("water", "juice", "cola", "beer", "wine"),
    "household": ("soap", "detergent", "shampoo", "paper", "cleaner"),
    # chocolate: it contains "cola".
    DEFAULT_CATEGORY: ("chocolate",),
}

CATEGORY_RULES = (
    *(CategoryRule(keyword, category) for category, keywords in _KEYWORDS.items() for keyword in keywords),
    # Above every other rule, so "Laptop Apple Macbook" does not go to Fresh.
    CategoryRule("laptop", DEFAULT_CATEGORY, priority=10),
)
