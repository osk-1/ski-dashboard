"""The one form that every source is turned into: UTC, cm, °C, km/h and percent."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

SNOW_HEIGHT = "snowHeight"
SNOW_CHANGE = "snowChange24h"
NEW_SNOW = "newSnow24h"
PRECIPITATION = "precipitation"
TEMPERATURE = "temperature"
SURFACE = "surfaceTemperature"
HUMIDITY = "humidity"
WIND = "wind"
GUST = "gust"
DIRECTION = "windDirection"


@dataclass(frozen=True)
class Station:
    """Where something is measured."""

    id: str
    name: str
    lon: float
    lat: float
    elevation: int

    def __post_init__(self) -> None:
        """Refuse an id that cannot be the name of a file."""
        if not re.fullmatch(r"[\w-]+", self.id, re.ASCII):
            msg = f"{self.id!r} is not a station id"
            raise ValueError(msg)


@dataclass(frozen=True)
class Reading:
    """One measured value."""

    station: str
    field: str
    time: str
    value: float


def utc(time: datetime) -> str:
    """Write a time so that text order is time order."""
    if time.tzinfo is None:
        msg = f"{time} has no time zone"
        raise ValueError(msg)
    return time.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ")
