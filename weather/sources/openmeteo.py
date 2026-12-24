"""Forecast from Open-Meteo for each shown station, free for private use."""

import json
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from itertools import batched, pairwise

ATTRIBUTION = "Weather data by Open-Meteo.com, CC BY 4.0"
FIELDS = {
    "temperature_2m": ("temperature", "°C"),
    "relative_humidity_2m": ("humidity", "%"),
    "wind_speed_10m": ("wind", "km/h"),
    "wind_gusts_10m": ("gust", "km/h"),
    "wind_direction_10m": ("windDirection", "°"),
    "precipitation": ("precipitation", "mm"),
    "snowfall": ("snowfall", "cm"),
}


def address(stations: list[dict]) -> str:
    """Ask for every station at its own height, which the model's ground may lack."""
    return (
        # why: a day in Austria begins the evening before in UTC.
        "https://api.open-meteo.com/v1/forecast?forecast_days=10&past_days=1"
        + "".join(
            f"&{ours}={','.join(str(station[theirs]) for station in stations)}"
            for ours, theirs in (
                ("latitude", "lat"),
                ("longitude", "lon"),
                ("elevation", "elevation"),
            )
        )
        + f"&hourly={','.join(FIELDS)}"
    )


def parse(raw: bytes, stations: list[dict]) -> list[dict]:
    """Read the hourly values of each station, in the order they were asked for."""
    replies = json.loads(raw)
    # why: for a single place the reply is not a list.
    replies = replies if isinstance(replies, list) else [replies]
    places = []
    for station, reply in zip(stations, replies, strict=True):
        hourly, units = reply["hourly"], reply["hourly_units"]
        if reply["utc_offset_seconds"] or any(
            units[key] != unit for key, (_, unit) in FIELDS.items()
        ):
            msg = f"the forecast came in other units: {units}"
            raise ValueError(msg)
        places.append(
            {key: station[key] for key in ("id", "name", "lon", "lat", "elevation")}
            | {
                "times": [f"{time}Z" for time in hourly["time"]],
                **{field: hourly[key] for key, (field, _) in FIELDS.items()},
            }
        )
    return places


# why: GeoSphere's C-LAEF is on a 1 km grid for 60 hours, and a 9 km model follows.
MODEL = "geosphere_seamless"
# why: the model tells rain from snow by height, and the app fills in between these.
HEIGHTS = (1000, 1500, 2000, 2500, 3000)
# why: about 1 km apart in the detail boxes, and about 5 km apart elsewhere.
FINE, COARSE = (27, 26), (6, 6)
# why: each point counts as one free call, and only 600 may come in a minute.
BATCH, PAUSE = 250, 30
FRESH = timedelta(hours=24)
# why: the app of the first version reads the 72 hours as `ahead`.
AHEAD = {
    "ahead24": timedelta(hours=24),
    "ahead48": timedelta(hours=48),
    "ahead": timedelta(hours=72),
}

type Bounds = tuple[float, float, float, float]
type Point = tuple[float, float]
type Ring = list[list[float]]
type Sums = dict[str, int | None]


def _cells(bounds: Bounds, size: tuple[int, int]) -> list[Point]:
    """Give the middles of the cells, row by row from the north-west."""
    west, south, east, north = bounds
    width, rows = size
    return [
        (
            round(west + (east - west) * (x + 0.5) / width, 4),
            round(north - (north - south) * (y + 0.5) / rows, 4),
        )
        for y in range(rows)
        for x in range(width)
    ]


def _inside(point: Point, ring: Ring) -> bool:
    """Count the sides of an outline that lie east of a point."""
    lon, lat = point
    return (
        sum(
            (a[1] > lat) != (b[1] > lat)
            and lon < a[0] + (lat - a[1]) / (b[1] - a[1]) * (b[0] - a[0])
            for a, b in pairwise(ring)
        )
        % 2
        == 1
    )


def _address(points: list[tuple[Point, int]]) -> str:
    """Ask for each point at its height."""
    return (
        # why: five days, so that 72 hours are left even late in the evening.
        "https://api.open-meteo.com/v1/forecast?forecast_days=5&past_days=1"
        f"&latitude={','.join(str(lat) for (_, lat), _ in points)}"
        f"&longitude={','.join(str(lon) for (lon, _), _ in points)}"
        f"&elevation={','.join(str(height) for _, height in points)}"
        f"&hourly=snowfall&models={MODEL}"
    )


def _sums(raw: bytes, count: int, now: datetime) -> list[Sums]:
    """Add up the new snow fallen and to come at every point of one reply."""
    replies = json.loads(raw)
    replies = replies if isinstance(replies, list) else [replies]
    if len(replies) != count:
        msg = f"new snow came for {len(replies)} points"
        raise ValueError(msg)
    # why: each hourly value is what fell in the hour before its time.
    hour = now.replace(minute=0, second=0, microsecond=0)
    spans = {"fresh": (hour - FRESH, hour)} | {
        name: (hour, hour + span) for name, span in AHEAD.items()
    }
    found = []
    for reply in replies:
        if reply["utc_offset_seconds"] or reply["hourly_units"]["snowfall"] != "cm":
            msg = f"new snow came in other units: {reply['hourly_units']}"
            raise ValueError(msg)
        snow = {
            datetime.fromisoformat(f"{time}+00:00"): cm
            for time, cm in zip(
                reply["hourly"]["time"], reply["hourly"]["snowfall"], strict=True
            )
        }
        sums: Sums = {}
        for name, (start, end) in spans.items():
            hours = int((end - start) / timedelta(hours=1))
            values = [snow.get(start + timedelta(hours=i + 1)) for i in range(hours)]
            # why: a missing hour must never look like no snow.
            sums[name] = None if None in values else round(sum(values))
        found.append(sums)
    return found


def _between(at: float, count: int) -> tuple[int, int, float]:
    """Give the two points around a place along a side, and how far to the second."""
    inside = min(max(at, 0), count - 1)
    first = min(int(inside), count - 2)
    return first, first + 1, inside - first


def _spread(coarse: list[int | None], at: int) -> int | None:
    """Give a fine cell its value from the four coarse points around it."""
    row, column = divmod(at, FINE[0])
    left, right, x = _between((column + 0.5) * COARSE[0] / FINE[0] - 0.5, COARSE[0])
    top, bottom, y = _between((row + 0.5) * COARSE[1] / FINE[1] - 0.5, COARSE[1])
    total = 0.0
    for line, down in ((top, 1 - y), (bottom, y)):
        a, b = coarse[line * COARSE[0] + left], coarse[line * COARSE[0] + right]
        if a is None or b is None:
            return None
        total += down * (a * (1 - x) + b * x)
    return round(total)


def fetch_snow(
    get: Callable[[str], bytes],
    bounds: Bounds,
    boxes: list[Ring],
    now: datetime,
    pause: Callable[[float], None] = time.sleep,
) -> dict:
    """Ask close points in the boxes and far ones elsewhere. Give one fine grid."""
    fine = _cells(bounds, FINE)
    close = [i for i, point in enumerate(fine) if any(_inside(point, b) for b in boxes)]
    points = _cells(bounds, COARSE) + [fine[i] for i in close]
    asked = [(point, height) for height in HEIGHTS for point in points]
    found: list[Sums] = []
    for i, batch in enumerate(batched(asked, BATCH, strict=False)):
        if i:
            pause(PAUSE)
        found += _sums(get(_address(list(batch))), len(batch), now)
    cm: dict[str, list[int | None]] = {name: [] for name in ("fresh", *AHEAD)}
    for level in batched(found, len(points), strict=True):
        for name, values in cm.items():
            coarse = [sums[name] for sums in level[: -len(close) or None]]
            own = dict(zip(close, level[len(coarse) :], strict=True))
            values += [
                own[i][name] if i in own else _spread(coarse, i)
                for i in range(len(fine))
            ]
    return {
        "time": f"{now:%Y-%m-%dT%H}:00Z",
        "bounds": list(bounds),
        "heights": list(HEIGHTS),
        "width": FINE[0],
        **cm,
    }
