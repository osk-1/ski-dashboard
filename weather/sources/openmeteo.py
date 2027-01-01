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
    "snow_depth": ("snowDepth", "m"),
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
# why: shelter changes within a few km, so wind is asked about 2 km apart elsewhere.
WIND = (14, 13)
# why: each point counts as one free call, and only 600 may come in a minute.
BATCH, PAUSE = 250, 30
# why: hours from now, a day back and three ahead, one picture every third hour.
HOURS = range(-24, 73, 3)
STEP = 3
NAMES = ("temperature", "wind", "gust", "direction")
ASKED = ("temperature_2m", "wind_speed_10m", "wind_gusts_10m", "wind_direction_10m")
UNITS = dict(zip(("snowfall", *ASKED), ("cm", "°C", "km/h", "km/h", "°"), strict=True))
# why: about 900 m to 4,200 m, from the lowest valley to above the highest peak.
PRESSURES = (900, 850, 800, 700, 600)
COVER = tuple(f"cloud_cover_{p}hPa" for p in PRESSURES)
HEIGHT = tuple(f"geopotential_height_{p}hPa" for p in PRESSURES)
CLOUD_MODEL = "icon_seamless"

type Bounds = tuple[float, float, float, float]
type Point = tuple[float, float]
type Ring = list[list[float]]
type Series = list[float | None]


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


def _address(points: list[tuple[Point, int]], asked: str, model: str) -> str:
    """Ask for each point at its height."""
    return (
        # why: five days, so that 72 hours are left even late in the evening.
        "https://api.open-meteo.com/v1/forecast?forecast_days=5&past_days=1"
        f"&latitude={','.join(str(lat) for (_, lat), _ in points)}"
        f"&longitude={','.join(str(lon) for (lon, _), _ in points)}"
        f"&elevation={','.join(str(height) for _, height in points)}"
        f"&hourly={asked}&models={model}"
    )


def _replies(raw: bytes, count: int) -> list[dict]:
    """Give the reply of every point, with the values of each variable by time."""
    replies = json.loads(raw)
    replies = replies if isinstance(replies, list) else [replies]
    if len(replies) != count:
        msg = f"the model answered for {len(replies)} points, not {count}"
        raise ValueError(msg)
    found = []
    for reply in replies:
        units = reply["hourly_units"]
        if reply["utc_offset_seconds"] or any(
            units.get(name, unit) != unit for name, unit in UNITS.items()
        ):
            msg = f"the model came in other units: {units}"
            raise ValueError(msg)
        times = [datetime.fromisoformat(f"{t}+00:00") for t in reply["hourly"]["time"]]
        found.append(
            {
                name: dict(zip(times, values, strict=True))
                for name, values in reply["hourly"].items()
                if name != "time"
            }
        )
    return found


def _ask(
    get: Callable[[str], bytes],
    points: list[tuple[Point, int]],
    asked: str,
    model: str,
    pause: Callable[[float], None],
) -> list[dict]:
    """Ask for all points, in batches that stay within the free calls a minute."""
    found = []
    for i, batch in enumerate(batched(points, BATCH, strict=False)):
        if i:
            pause(PAUSE)
        found += _replies(get(_address(list(batch), asked, model)), len(batch))
    return found


def _steps(now: datetime) -> list[datetime]:
    """Give the times of the pictures."""
    hour = now.replace(minute=0, second=0, microsecond=0)
    return [hour + timedelta(hours=ahead) for ahead in HOURS]


def _fallen(snow: dict, end: datetime) -> float | None:
    """Add up the new snow of the hours before a time."""
    # why: each hourly value is what fell in the hour before its time.
    values = [snow.get(end - timedelta(hours=i)) for i in range(STEP)]
    # why: a missing hour must never look like no snow.
    return None if None in values else round(sum(values), 1)


def _between(at: float, count: int) -> tuple[int, int, float]:
    """Give the two points around a place along a side, and how far to the second."""
    inside = min(max(at, 0), count - 1)
    first = min(int(inside), count - 2)
    return first, first + 1, inside - first


def _spread(coarse: Series, at: int) -> float | None:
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
    return round(total, 1)


def _nearest(at: int) -> int:
    """Give the far wind point closest to a fine cell."""
    row, column = divmod(at, FINE[0])
    return (row * WIND[1] // FINE[1]) * WIND[0] + column * WIND[0] // FINE[0]


def fetch_overlays(
    get: Callable[[str], bytes],
    bounds: Bounds,
    boxes: list[Ring],
    now: datetime,
    pause: Callable[[float], None] = time.sleep,
) -> dict:
    """Ask close points in the boxes and far ones elsewhere, hour by hour."""
    fine = _cells(bounds, FINE)
    close = [i for i, point in enumerate(fine) if any(_inside(point, b) for b in boxes)]
    points = _cells(bounds, COARSE) + [fine[i] for i in close]
    asked = [(point, height) for height in HEIGHTS for point in points]
    found = _ask(get, asked, "snowfall,temperature_2m", MODEL, pause)
    levels = [list(level) for level in batched(found, len(points), strict=True)]
    size = COARSE[0] * COARSE[1]

    def grid(level: list[dict], value: Callable[[dict], float | None]) -> Series:
        """Give every fine cell its value: its own where asked, else in between."""
        coarse = [value(reply) for reply in level[:size]]
        own = dict(zip(close, level[size:], strict=True))
        return [
            value(own[i]) if i in own else _spread(coarse, i) for i in range(len(fine))
        ]

    steps = _steps(now)
    # why: a direction cannot be mixed, so a far cell takes its nearest point whole.
    far = sorted({_nearest(i) for i in range(len(fine)) if i not in close})
    spots = _cells(bounds, WIND)
    # why: by default a sheltered model cell of about the asked height is taken instead.
    wind = _ask(
        get,
        [(fine[i], HEIGHTS[0]) for i in close] + [(spots[i], HEIGHTS[0]) for i in far],
        ",".join(ASKED[1:]),
        f"{MODEL}&cell_selection=nearest",
        pause,
    )
    own = dict(zip(close, wind, strict=False))
    apart = dict(zip(far, wind[len(close) :], strict=True))
    near = [own[i] if i in own else apart[_nearest(i)] for i in range(len(fine))]
    return {
        "time": f"{now:%Y-%m-%dT%H}:00Z",
        "bounds": list(bounds),
        "heights": list(HEIGHTS),
        "width": FINE[0],
        "coarse": COARSE[0],
        "hours": list(HOURS),
        "snow": [
            [
                cm
                for level in levels
                for cm in grid(level, lambda r, t=t: _fallen(r["snowfall"], t))
            ]
            for t in steps
        ],
        # why: it depends mostly on the height, so the far points are close enough.
        "temperature": [
            [r["temperature_2m"].get(t) for level in levels for r in level[:size]]
            for t in steps
        ],
        **{
            name: [[r[variable].get(t) for r in near] for t in steps]
            for name, variable in zip(NAMES[1:], ASKED[1:], strict=True)
        },
    }


def fetch_clouds(get: Callable[[str], bytes], bounds: Bounds, now: datetime) -> dict:
    """Ask how much cloud there is at some heights, and how high those are."""
    points = [(point, 1500) for point in _cells(bounds, COARSE)]
    asked = ",".join(COVER + HEIGHT)
    found = _ask(get, points, asked, CLOUD_MODEL, time.sleep)
    steps = _steps(now)
    heights = []
    for t in steps:
        row = []
        for name in HEIGHT:
            values = [r[name].get(t) for r in found]
            known = [v for v in values if v is not None]
            row.append(round(sum(known) / len(known)) if known else None)
        heights.append(row)
    return {
        "time": f"{now:%Y-%m-%dT%H}:00Z",
        "bounds": list(bounds),
        "width": COARSE[0],
        "hours": list(HOURS),
        "heights": heights,
        "cover": [[r[name].get(t) for name in COVER for r in found] for t in steps],
    }
