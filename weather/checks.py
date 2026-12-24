"""Marks doubtful values. It never changes one."""

from datetime import datetime, timedelta

from model import DIRECTION, GUST, HUMIDITY, SNOW_HEIGHT, SURFACE, TEMPERATURE, WIND

type Point = tuple[str, float]
type Series = dict[str, list[Point]]

# why: proven in ski-dashboard. Wet humidity sensors read up to 103.
LIMITS = {
    SNOW_HEIGHT: (0, 800),
    TEMPERATURE: (-45, 35),
    SURFACE: (-60, 70),
    HUMIDITY: (0, 103),
    WIND: (0, 250),
    GUST: (0, 250),
    DIRECTION: (0, 360),
}
JUMPS = {SNOW_HEIGHT: (-15, 30), TEMPERATURE: (-8, 8)}
STUCK_HOURS = 6
MOVING_WIND = 5
FROZEN_HOURS = 3
FROZEN_HUMIDITY = 95


def _run(points: list[Point], end: int, hours: int) -> list[Point]:
    """Give the last points up to `end`, or none if an hour is missing."""
    run = points[max(0, end + 1 - hours) : end + 1]
    if len(run) < hours:
        return []
    first, last = (datetime.fromisoformat(run[i][0][:13] + ":00Z") for i in (0, -1))
    return run if last - first == timedelta(hours=hours - 1) else []


def _values(series: Series, field: str) -> dict[str, float]:
    """Give the values of a field by hour."""
    return {time[:13]: value for time, value in series.get(field, [])}


def _jumped(field: str, points: list[Point], i: int) -> bool:
    pair = _run(points, i, 2)
    if field not in JUMPS or not pair:
        return False
    fall, rise = JUMPS[field]
    return not fall <= pair[1][1] - pair[0][1] <= rise


def _stuck(field: str, points: list[Point], i: int, wind: dict[str, float]) -> bool:
    run = _run(points, i, STUCK_HOURS)
    if not run or len({value for _, value in run}) > 1:
        return False
    # why: in calm air a wind vane may rest.
    return field == TEMPERATURE or (
        field == DIRECTION
        and all(wind.get(time[:13], 0) > MOVING_WIND for time, _ in run)
    )


def _frozen_hours(series: Series) -> set[str]:
    """Find hours at the end of a still, cold and wet spell: ice holds the sensor."""
    cold, wet = _values(series, TEMPERATURE), _values(series, HUMIDITY)
    points = series.get(WIND, [])
    found = set()
    for i, (end, _) in enumerate(points):
        run = _run(points, i, FROZEN_HOURS)
        if run and all(
            value == 0
            and cold.get(time[:13], 0) < 0
            and wet.get(time[:13], 0) > FROZEN_HUMIDITY
            for time, value in run
        ):
            found.add(end[:13])
    return found


def flags(series: Series) -> dict[str, list[str | None]]:
    """Give a reason for each doubtful value, in the order of the points."""
    frozen = _frozen_hours(series)
    wind = _values(series, WIND)
    wind_times = dict(series.get(WIND, []))

    def reason(field: str, points: list[Point], i: int) -> str | None:
        time, value = points[i]
        low, high = LIMITS.get(field, (value, value))
        doubts = {
            "out of range": not low <= value <= high,
            "jump": _jumped(field, points, i),
            "stuck": _stuck(field, points, i, wind),
            "gust below wind": field == GUST and value < wind_times.get(time, value),
            "frozen": field in (WIND, GUST, DIRECTION) and time[:13] in frozen,
        }
        return next((name for name, found in doubts.items() if found), None)

    return {
        field: [reason(field, points, i) for i in range(len(points))]
        for field, points in series.items()
    }
