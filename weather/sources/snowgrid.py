"""Snow depth of GeoSphere's SNOWGRID model: one value per km² and day."""

import json
from datetime import datetime, timedelta
from itertools import batched, pairwise

ATTRIBUTION = (
    "Snow depth: GeoSphere Austria, SNOWGRID, https://doi.org/10.60669/fsxx-6977, "
    "CC BY 4.0"
)
ADDRESS = (
    "https://dataset.api.hub.geosphere.at/v1/grid/historical/snowgrid_cl-v2-1d-1km"
    "?parameters=snow_depth&output_format=geojson"
)
# why: degrees around the map, so that no cell ends inside it.
MARGIN = 0.03
# why: the newest day is usually yesterday or the day before.
BACK = timedelta(days=7)
# why: no values beyond the border. More gaps than that are a fault.
GAPS = 0.1

type Point = tuple[float, float]


def address(bounds: tuple[float, float, float, float], now: datetime) -> str:
    """Ask for the last days, because it is not known which one is the newest."""
    west, south, east, north = bounds
    box = (south - MARGIN, west - MARGIN, north + MARGIN, east + MARGIN)
    return (
        f"{ADDRESS}&start={now - BACK:%Y-%m-%d}&end={now:%Y-%m-%d}"
        f"&bbox={','.join(f'{degrees:.4f}' for degrees in box)}"
    )


def _corner(at: Point, beside: Point, along: Point) -> Point:
    """Go from the middle of the outermost cell to its outer corner."""
    lon, lat = (
        a + (a - b) / 2 + (a - c) / 2 for a, b, c in zip(at, beside, along, strict=True)
    )
    return round(lon, 5), round(lat, 5)


def parse(raw: bytes) -> dict:
    """Read the newest day. The cells come in columns, each from south to north."""
    reply = json.loads(raw)
    cells = []
    for feature in reply["features"]:
        depth = feature["properties"]["parameters"]["snow_depth"]
        if depth["unit"] != "m":
            msg = f"the snow depth came in {depth['unit']}"
            raise ValueError(msg)
        lon, lat = feature["geometry"]["coordinates"]
        metres = depth["data"][-1]
        # why: a missing value must never look like bare ground.
        cells.append(((lon, lat), None if metres is None else round(metres * 100)))
    if sum(cm is None for _, cm in cells) > GAPS * len(cells):
        msg = "too many cells have no snow depth"
        raise ValueError(msg)
    falls = (i for i, (a, b) in enumerate(pairwise(cells), 1) if b[0][1] < a[0][1])
    height = next(falls, len(cells))
    columns = list(batched(cells, height, strict=True))
    if any(a[-1][0][0] >= b[0][0][0] for a, b in pairwise(columns)):
        msg = "the cells came in another order"
        raise ValueError(msg)
    places = [[place for place, _ in column] for column in columns]
    first, second, *_, before, last = places
    return {
        "day": reply["timestamps"][-1][:10],
        "corners": [
            _corner(first[-1], second[-1], first[-2]),
            _corner(last[-1], before[-1], last[-2]),
            _corner(last[0], before[0], last[1]),
            _corner(first[0], second[0], first[1]),
        ],
        "width": len(columns),
        "cm": [column[row][1] for row in reversed(range(height)) for column in columns],
    }
