"""Keeps one value per hour of each station, with the time it was measured."""

import sys
from collections.abc import Iterable
from datetime import datetime, timedelta

from checks import Series, flags
from model import (
    GUST,
    HUMIDITY,
    SNOW_HEIGHT,
    TEMPERATURE,
    WIND,
    Reading,
    utc,
)

# why: a clock may be a little ahead. Further in the future, the age is unknown.
AHEAD = timedelta(minutes=10)


def merge(old: dict, readings: Iterable[Reading], now: datetime) -> dict:
    """Add the readings of one station. The last value of an hour stands for it.

    Every hour is kept for good.
    """
    # shortcut: each run reads all of it, about 1 MB a station and year. Split it
    # by year when a run takes too long.
    newest = utc(now + AHEAD)
    points = [(field, *point[:2]) for field, list_ in old.items() for point in list_]
    points += [(reading.field, reading.time, reading.value) for reading in readings]
    hours: dict[str, dict[str, tuple[str, float]]] = {}
    for field, time, value in points:
        if time > newest:
            sys.stderr.write(f"ignored {field} from the future: {time}\n")
        else:
            kept = hours.setdefault(field, {})
            if time >= kept.get(time[:13], ("",))[0]:
                kept[time[:13]] = (time, value)
    series: Series = {field: sorted(kept.values()) for field, kept in hours.items()}
    reasons = flags(series)
    return {
        field: [
            [*point, reason] if reason else [*point]
            for point, reason in zip(points, reasons[field], strict=True)
        ]
        for field, points in series.items()
    }


def week(history: dict, now: datetime) -> dict:
    """Give what the app draws: the values of the last seven days."""
    oldest = utc(now - timedelta(days=7))
    return {
        field: [point for point in history[field] if point[0] >= oldest]
        for field in (SNOW_HEIGHT, TEMPERATURE, HUMIDITY, WIND, GUST)
        if field in history
    }


def latest(history: dict, now: datetime) -> dict:
    """Give the newest value of each field. A sensor silent for three days has none."""
    oldest = utc(now - timedelta(days=3))
    return {
        field: points[-1]
        for field, points in history.items()
        if points[-1][0] >= oldest
    }
