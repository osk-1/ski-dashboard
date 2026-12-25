"""The corrected depth is what people read off the map."""

import json
from datetime import UTC, datetime

from correct import HEIGHTS, cell_middles, correct

NOW = datetime(2026, 12, 25, 8, 0, tzinfo=UTC)
# why: tuples, as snowgrid.parse gives them.
CORNERS = [tuple(at) for at in json.loads(HEIGHTS.read_text())["corners"]]


def station(lon: float, depth: float, time: str = "2026-12-25T07:00Z") -> dict:
    return {
        "lon": lon,
        "lat": 47.147,
        "elevation": 2200,
        "latest": {"snowHeight": [time, depth]},
    }


def test_the_map_moves_towards_the_stations_but_not_past_them() -> None:
    """Stale, few or missing values must never change or invent a depth."""
    metres = json.loads(HEIGHTS.read_text())["metres"]
    snow = {"corners": CORNERS, "width": 33, "cm": [None, *[100] * (len(metres) - 1)]}
    deep = [station(lon, 160) for lon in (10.21, 10.25, 10.27)]
    found = correct(snow, deep, NOW)
    assert found["cm"] == snow["cm"]
    assert found["corrected"][0] is None
    assert all(100 <= cm < 160 for cm in found["corrected"][1:])
    assert max(found["corrected"][1:]) > 130
    assert found["stations"] == "2026-12-25"
    old = station(10.27, 160, "2026-12-23T07:00Z")
    assert correct(snow, [*deep[:2], old], NOW) == snow


def test_cells_lie_where_the_askew_grid_puts_them() -> None:
    """A kilometre off, a station is held against the wrong slope."""
    corners = [[10, 47], [10.4, 47.2], [10.5, 46.8], [10.1, 46.6]]
    places = cell_middles({"corners": corners, "width": 2, "cm": [0] * 4})
    assert [(round(lon, 3), round(lat, 3)) for lon, lat in places] == [
        (10.125, 46.95),
        (10.325, 47.05),
        (10.175, 46.75),
        (10.375, 46.85),
    ]
