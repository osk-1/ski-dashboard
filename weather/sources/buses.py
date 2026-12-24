"""Bus timetables of Vorarlberg and Tirol, cut down to the stops on the map."""

import csv
import json
from collections import defaultdict
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from io import BytesIO, TextIOWrapper
from urllib.error import HTTPError
from zipfile import ZipFile

import web

ATTRIBUTION = (
    "Data source: Mobilitätsverbünde Österreich OG - data.mobilitaetsverbuende.at"
)
ADDRESS = "https://data.mobilitaetsverbuende.at/api/public/v1/data-sets"
SIGN_IN = (
    "https://user.mobilitaetsverbuende.at/auth/realms/dbp-public"
    "/protocol/openid-connect/token"
)
# why: Vorarlberg, Tirol. A line in both is taken from the first.
REGIONS = ("75", "76")
# why: the whole timetable, as the next fetch can be months away.
AHEAD = timedelta(days=366)
ONE_DAY = timedelta(days=1)
WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
ADDED, REMOVED = "1", "2"
NO_BOARDING = "1"


def fetch(username: str, password: str) -> list[list[bytes]]:
    """Get the timetables of each region: one a year, and two around the change."""
    sets = json.loads(web.get(f"{ADDRESS}?tagFilterModeInclusive=false"))
    versions = {entry["id"]: entry["activeVersions"] for entry in sets}
    login = {
        "client_id": "dbp-public-ui",
        "grant_type": "password",
        "scope": "openid",
        "username": username,
        "password": password,
    }
    token = json.loads(_ask(SIGN_IN, form=login))["access_token"]
    return [
        [
            _ask(f"{ADDRESS}/{region}/{version['year']}/file", token=token)
            for version in versions[region]
        ]
        for region in REGIONS
    ]


def _ask(url: str, form: dict[str, str] | None = None, token: str = "") -> bytes:
    """Fetch for the signed-in user, and keep the site's reason if it says no."""
    try:
        return web.get(url, form=form, token=token)
    except HTTPError as error:
        reason = error.read().decode(errors="replace")[:500]
        msg = f"{url} answered {error.code}: {reason}"
        raise ValueError(msg) from error


def _rows(archive: ZipFile, name: str) -> Iterator[dict[str, str]]:
    with archive.open(name) as file:
        yield from csv.DictReader(TextIOWrapper(file, "utf-8-sig"))


def _day(text: str) -> date:
    return datetime.strptime(text, "%Y%m%d").date()  # noqa: DTZ007, a day has no zone


def _services(archive: ZipFile, days: list[date]) -> tuple[dict[str, set[date]], date]:
    """Tell on which of these days each service runs, and the timetable's last day."""
    services, last = defaultdict(set), date.min
    # why: a timetable has one of these files or both.
    names = archive.namelist()
    if "calendar.txt" in names:
        for row in _rows(archive, "calendar.txt"):
            start, end = _day(row["start_date"]), _day(row["end_date"])
            last = max(last, end)
            services[row["service_id"]] |= {
                day
                for day in days
                if start <= day <= end and row[WEEKDAYS[day.weekday()]] == "1"
            }
    if "calendar_dates.txt" in names:
        for row in _rows(archive, "calendar_dates.txt"):
            day = _day(row["date"])
            if row["exception_type"] == REMOVED:
                services[row["service_id"]].discard(day)
            elif row["exception_type"] == ADDED:
                last = max(last, day)
                if day in days:
                    services[row["service_id"]].add(day)
    return services, last


def _station(stop: str) -> str:
    """Name the whole stop, such as at:48:376. The rest is the side of the road."""
    return ":".join(stop.split(":")[:3])


def _minute(row: dict[str, str]) -> int:
    """Count the minutes since midnight. After midnight, a day's last buses go on."""
    hours, minutes, _ = (row["departure_time"] or row["arrival_time"]).split(":")
    return int(hours) * 60 + int(minutes)


def _is_bus(route: dict[str, str]) -> bool:
    """Read the kind of vehicle: 3 is a bus, and so are the finer kinds from 700."""
    kind = int(route["route_type"])
    return kind == 3 or 700 <= kind < 800  # noqa: PLR2004


class _Timetable:
    """Collects the buses that call at our stops."""

    def __init__(self, stops: dict[str, str], today: date) -> None:
        self.wanted = {station: place for place, station in stops.items()}
        # why: yesterday's last buses can still be on the road.
        self.days = [
            today + ONE_DAY * ahead for ahead in range(-1, AHEAD // ONE_DAY + 1)
        ]
        self.trips: list[dict] = []
        self.stops: dict[str, list[tuple[int, int]]] = {}

    def add(self, raw: bytes, seen: set[str]) -> tuple[set[str], date]:
        """Add one file without the lines already seen. Give its lines and last day."""
        with ZipFile(BytesIO(raw)) as archive:
            services, last = _services(archive, self.days)
            names = {}
            for row in _rows(archive, "stops.txt"):
                names[row["stop_id"]] = row["stop_name"]
                if place := self.wanted.get(_station(row["stop_id"])):
                    self.stops.setdefault(place, [])
            routes = {
                row["route_id"]: row["route_short_name"]
                for row in _rows(archive, "routes.txt")
                if _is_bus(row) and row["route_short_name"] not in seen
            }
            trips = {
                row["trip_id"]: row
                for row in _rows(archive, "trips.txt")
                if row["route_id"] in routes and services.get(row["service_id"])
            }
            ours = {
                row["trip_id"]
                for row in _rows(archive, "stop_times.txt")
                if _station(row["stop_id"]) in self.wanted and row["trip_id"] in trips
            }
            calls = defaultdict(list)
            for row in _rows(archive, "stop_times.txt"):
                # why: some stops in between have no time of their own.
                if row["trip_id"] in ours and (
                    row["departure_time"] or row["arrival_time"]
                ):
                    calls[row["trip_id"]].append(row)
        for trip_id, unsorted in calls.items():
            rows = sorted(unsorted, key=lambda row: int(row["stop_sequence"]))
            trip = trips[trip_id]
            self._add_trip(
                {
                    "line": routes[trip["route_id"]],
                    "to": trip["trip_headsign"] or names[rows[-1]["stop_id"]],
                    "days": sorted(map(str, services[trip["service_id"]])),
                    "calls": [(names[row["stop_id"]], _minute(row)) for row in rows],
                },
                rows,
            )
        return {routes[trips[trip]["route_id"]] for trip in ours}, last

    def _add_trip(self, trip: dict, rows: list[dict[str, str]]) -> None:
        """Note where people can get on: not at the last stop."""
        for i, row in enumerate(rows[:-1]):
            place = self.wanted.get(_station(row["stop_id"]))
            if place and row.get("pickup_type") != NO_BOARDING:
                self.stops[place].append((len(self.trips), i))
        self.trips.append(trip)


def parse(
    regions: list[list[bytes]],
    stops: dict[str, str],
    today: date,
    stored: date = date.min,
) -> dict:
    """Read the timetables. `stops` gives the timetable's number for each place.

    `stored` is the last day of the copy we have, which an older file must not replace.
    """
    table = _Timetable(stops, today)
    seen, until = set(), table.days[-1]
    for files in regions:
        added = [table.add(raw, seen) for raw in files]
        until = min(until, max(last for _, last in added))
        seen = seen.union(*(lines for lines, _ in added))
    if until < max(today, stored):
        msg = f"the timetable ended on {until}, before today or the copy we have"
        raise ValueError(msg)
    if not any(table.stops.values()):
        msg = "no bus leaves from any of our stops"
        raise ValueError(msg)
    days = list(dict.fromkeys(tuple(trip["days"]) for trip in table.trips))
    names = list(
        dict.fromkeys(name for trip in table.trips for name, _ in trip["calls"])
    )
    day_at = {entry: i for i, entry in enumerate(days)}
    name_at = {name: i for i, name in enumerate(names)}
    return {
        "until": str(until),
        "days": days,
        "names": names,
        "trips": [
            {
                "line": trip["line"],
                "to": trip["to"],
                "days": day_at[tuple(trip["days"])],
                "calls": [(name_at[name], minute) for name, minute in trip["calls"]],
            }
            for trip in table.trips
        ],
        "stops": table.stops,
    }
