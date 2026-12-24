"""National stations of GeoSphere Austria. Wind comes in m/s."""

import json
from datetime import UTC, datetime, timedelta

from model import (
    DIRECTION,
    GUST,
    HUMIDITY,
    PRECIPITATION,
    SNOW_HEIGHT,
    TEMPERATURE,
    WIND,
    Reading,
    Station,
    utc,
)
from web import Get

ADDRESS = "https://dataset.api.hub.geosphere.at/v1/station/"
RAIN = "RR"
HOUR = timedelta(hours=1)
ATTRIBUTION = "Data source: GeoSphere Austria - https://data.hub.geosphere.at"
STATIONS = {
    "11311": ("St. Anton (Tal)", 1304),
    "11110": ("Galzig", 2079),
    "11124": ("Valluga", 2805),
    "11307": ("Langen am Arlberg", 1221),
}
FIELDS = {
    "SCHNEE": (SNOW_HEIGHT, 1),
    "TL": (TEMPERATURE, 1),
    "RF": (HUMIDITY, 1),
    "FF": (WIND, 3.6),
    "FFX": (GUST, 3.6),
    "DD": (DIRECTION, 1),
}


def _rain(station: str, times: list[datetime], values: list) -> list[Reading]:
    """Add up the six ten-minute amounts that end at each full hour."""
    by_time = dict(zip(times, values, strict=True))
    readings = []
    for end in (time for time in times if not time.minute):
        parts = [by_time.get(end - timedelta(minutes=10 * i)) for i in range(6)]
        if None not in parts:
            total = round(sum(parts), 1)
            readings.append(Reading(station, PRECIPITATION, utc(end), total))
    return readings


def fetch(get: Get, since: datetime, now: datetime) -> list[bytes]:
    """Get everything since the last run, and the newest values."""
    query = (
        f"tawes-v1-10min?parameters={','.join(FIELDS)},{RAIN}"
        f"&station_ids={','.join(STATIONS)}"
    )
    # why: an hour's rain needs all of its six parts.
    since = min(since, now.replace(minute=0, second=0, microsecond=0) - HOUR)
    start, end = (f"{time.astimezone(UTC):%Y-%m-%dT%H:%M}" for time in (since, now))
    return [
        get(f"{ADDRESS}historical/{query}&start={start}&end={end}"),
        get(f"{ADDRESS}current/{query}"),
    ]


def parse(raw: bytes) -> tuple[list[Station], list[Reading]]:
    """Read one reply: a list of times, and as many values for each field."""
    reply = json.loads(raw)
    moments = [datetime.fromisoformat(time) for time in reply["timestamps"]]
    times = [utc(time) for time in moments]
    stations, readings = [], []
    for feature in reply["features"]:
        number = feature["properties"]["station"]
        station = f"TAWES-{number}"
        name, elevation = STATIONS[number]
        lon, lat = feature["geometry"]["coordinates"][:2]
        stations.append(Station(station, name, lon, lat, elevation))
        for key, values in feature["properties"]["parameters"].items():
            if key == RAIN:
                readings += _rain(station, moments, values["data"])
                continue
            field, factor = FIELDS[key]
            # why: the fields are measured at different times, so some are still empty.
            readings += [
                Reading(station, field, time, round(value * factor, 1))
                for time, value in zip(times, values["data"], strict=True)
                if value is not None
            ]
    return stations, readings
