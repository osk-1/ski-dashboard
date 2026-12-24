"""Stations of the Tirol avalanche service. Already in cm, °C and km/h."""

import json
import sys
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError

from model import (
    DIRECTION,
    GUST,
    HUMIDITY,
    SNOW_CHANGE,
    SNOW_HEIGHT,
    SURFACE,
    TEMPERATURE,
    WIND,
    Reading,
    Station,
    utc,
)
from web import Get

ADDRESS = "https://static.avalanche.report/weather_stations/"
ATTRIBUTION = "Stations: Lawinenwarndienst Tirol, avalanche.report, CC BY 4.0"
# why: after a few dozen files the server often lets connections hang.
MOST_HOURS = 12
# why: no N24, it also comes from places without a snow sensor.
SNOW = {"HS": SNOW_HEIGHT, "HSD24": SNOW_CHANGE}
OTHER = {
    "LT": TEMPERATURE,
    "OFT": SURFACE,
    "RH": HUMIDITY,
    "WG": WIND,
    "WG_BOE": GUST,
    "WR": DIRECTION,
}


def fetch(get: Get, since: datetime, now: datetime) -> list[bytes]:
    """Get the hourly files since the last run, and then the current values."""
    current = get(ADDRESS + "stations.geojson")
    replies = []
    hour = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    for back in range(1, MOST_HOURS + 1):
        past = hour - timedelta(hours=back)
        if past <= since:
            break
        try:
            replies.append(get(f"{ADDRESS}{past:%Y-%m-%d_%H}-00_stations.geojson"))
        except OSError as error:  # why: a hole in the history is fine.
            sys.stderr.write(f"tirol: no file for {past:%Y-%m-%d %H} UTC: {error}\n")
            if not isinstance(error, HTTPError):
                break  # why: network down, each try takes a minute.
    return [*replies, current]


def parse(raw: bytes) -> tuple[list[Station], list[Reading]]:
    """Read one file."""
    stations, readings = [], []
    for feature in json.loads(raw)["features"]:
        values = feature["properties"]
        name = values.get("LWD-Nummer") or feature["id"]
        lon, lat, elevation = feature["geometry"]["coordinates"]
        stations.append(Station(name, values["name"], lon, lat, round(elevation)))
        if not values.get("date"):
            continue
        # why: an hourly file can repeat an old value, so only its own time counts.
        time = utc(datetime.fromisoformat(values["date"]))
        # why: numbers ending in 1 are wind masts, where the snow is blown away.
        fields = OTHER if name.endswith("1") else SNOW | OTHER
        readings += [
            Reading(name, field, time, round(float(values[key]), 1))
            for key, field in fields.items()
            if values.get(key) is not None
        ]
    return stations, readings
