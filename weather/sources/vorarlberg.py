"""Stations of the Vorarlberg avalanche service, for the ski-dashboard page only."""

import gzip
import json
import sys
from datetime import UTC, datetime, timedelta

from model import (
    DIRECTION,
    GUST,
    HUMIDITY,
    PRECIPITATION,
    SNOW_CHANGE,
    SNOW_HEIGHT,
    TEMPERATURE,
    WIND,
    Reading,
    Station,
    utc,
)
from web import Get

ADDRESS = "https://lawinen.at/smet/vor/"
# why: no licence is stated, so the map does not show them.
ATTRIBUTION = "Stations: Lawinenwarndienst Vorarlberg"
STATIONS = ("ZURS1", "LECA1", "LECH1", "LANG1", "ALBO2", "VALL1")
NONE = -999
# column or property: field, factor, shift
FIELDS = {
    "TA": (TEMPERATURE, 1, -273.15),
    "HS": (SNOW_HEIGHT, 100, 0),
    "HSD_24": (SNOW_CHANGE, 100, 0),
    "VW": (WIND, 3.6, 0),
    "VW_MAX": (GUST, 3.6, 0),
    "DW": (DIRECTION, 1, 0),
}


def fetch(get: Get, since: datetime, now: datetime) -> list[bytes]:
    """Get the current values, and once an hour the last week of each station."""
    files = [get(ADDRESS + "stations_vor.geojson")]
    if since < now.astimezone(UTC).replace(minute=0, second=0, microsecond=0):
        for name in STATIONS:
            try:
                packed = get(f"{ADDRESS}woche/{name}.smet.gz")
                files.insert(0, f"{name}\n".encode() + gzip.decompress(packed))
            except (OSError, EOFError) as error:  # why: a hole in the history is fine.
                sys.stderr.write(f"vorarlberg: no week of {name}: {error}\n")
    return files


def _reading(station: str, key: str, time: str, value: float) -> Reading:
    field, factor, shift = FIELDS[key]
    value = value * factor + shift
    # why: sensors read slightly below zero on bare ground.
    if field == SNOW_HEIGHT:
        value = max(value, 0)
    return Reading(station, field, time, round(value, 1))


def _week(text: str) -> list[Reading]:
    """Read the full hours of a SMET file: one row each five minutes."""
    name, text = text.split("\n", 1)
    head, _, data = text.partition("[DATA]")
    lines = (line.partition("=") for line in head.splitlines())
    header = {key.strip(): value.strip() for key, _, value in lines if value}
    columns = header["fields"].split()
    nodata = float(header.get("nodata", NONE))
    rows = {}
    for line in data.split("\n"):
        if line.strip():
            time, *values = line.split()
            rows[datetime.fromisoformat(time)] = {
                column: float(value)
                for column, value in zip(columns[1:], values, strict=False)
                if float(value) != nodata
            }
    station, readings = f"VOR-{name}", []
    for time, row in rows.items():
        if time.minute:
            continue
        at = utc(time)
        readings += [_reading(station, k, at, v) for k, v in row.items() if k in FIELDS]
        if "RH" in row:
            readings.append(Reading(station, HUMIDITY, at, round(row["RH"] * 100, 1)))
        rain = [
            rows.get(time - timedelta(minutes=5 * i), {}).get("PSUM") for i in range(12)
        ]
        # why: a missing part must never look like less rain.
        if None not in rain:
            readings.append(Reading(station, PRECIPITATION, at, round(sum(rain), 1)))
    return readings


def parse(raw: bytes) -> tuple[list[Station], list[Reading]]:
    """Read the current values, or the week of one station."""
    if not raw.startswith(b"{"):
        return [], _week(raw.decode())
    stations, readings = [], []
    for feature in json.loads(raw)["features"]:
        values = feature["properties"]
        if values.get("shortName") not in STATIONS:
            continue
        name = f"VOR-{values['shortName']}"
        lon, lat, elevation = feature["geometry"]["coordinates"]
        stations.append(Station(name, values["name"], lon, lat, int(elevation)))
        if values.get("date"):
            time = utc(datetime.fromisoformat(values["date"]))
            readings += [
                _reading(name, key, time, float(values[key]))
                for key in FIELDS
                if values.get(key) is not None
            ]
    return stations, readings
