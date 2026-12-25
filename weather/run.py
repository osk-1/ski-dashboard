"""Asks every source that is due, then publishes. `run.py <folder>` writes there."""

import argparse
import json
import os
import sys
import tomllib
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from zipfile import BadZipFile

import web
from correct import HOURLY, cell_middles, correct, km
from history import latest, merge, week
from model import Reading, Station, utc
from schedule import OPENS, VIENNA, is_due, is_open
from sources import (
    avalanche,
    bulletins,
    buses,
    geosphere,
    openmeteo,
    snowgrid,
    tirol,
    vorarlberg,
)
from store import R2, Folder, Store

# why: copies of arlberg-map's content/. Change them there first.
AREA = Path(__file__).parent / "area.geojson"
STOPS = Path(__file__).parent / "stops.toml"
STATIONS = {"tirol": tirol, "geosphere": geosphere, "vorarlberg": vorarlberg}
# why: no data and bare ground are both 0, so an empty picture must not pass.
LEAST = 1 / 3
# why: just off the map, but on the ski-dashboard page.
ALSO = {"KSPI2"}
# why: not shown, but their history is kept in case that changes.
HIDDEN = {
    # why: not wanted on the map.
    "KDIA2",
    "KGRO1",
    "GAMA2",
    "KSIN2",
    # why: run by others, so the avalanche service's licence may not cover them.
    "2b005a96-569d-79fc-69de-07b60710c25a",  # Kaisers
    "c9b477f0-c934-013d-99fc-5af9cc682f9b",  # Kartellboden-Damm
}
CLOSE_UP = {"SKAP1", "SAGA1", "SAYO1", "SARE1"}
BULLETINS = {
    "bulletin-tirol": (bulletins.TIROL, "Bulletin: avalanche.report, CC BY 4.0"),
    "bulletin-vorarlberg": (
        bulletins.VORARLBERG,
        "Bulletin: Land Vorarlberg, lawinen-warnung.eu, CC BY 4.0",
    ),
}
FORECAST = "forecast"
SNOW = "snow"
OVERLAYS = "overlays"
CLOUDS = "clouds"
BUSES = "buses"
# why: winter's times change around its start and end. Pairs are (month, day).
BUS_WEEKS = (((12, 1), (12, 21)), ((3, 25), (4, 14)))
WEEK = timedelta(days=7)
FAULTS = (
    OSError,
    HTTPException,
    BadZipFile,
    AttributeError,
    LookupError,
    TypeError,
    ValueError,
)
GAP = timedelta(days=7)
# why: GitHub emails on each failed run, so fail on the third, then once a day.
ALARM = 3
# why: under the gap between two backup runs.
LATE = timedelta(hours=2)


def detail_boxes() -> list[list[list[float]]]:
    """Give the outlines of the areas with the finest heights."""
    features = json.loads(AREA.read_text())["features"]
    return [
        f["geometry"]["coordinates"][0]
        for f in features
        if f["properties"]["name"] == "1m"
    ]


def map_bounds() -> tuple[float, float, float, float]:
    """Give west, south, east and north of the outer box of the map."""
    features = json.loads(AREA.read_text())["features"]
    outer = next(f for f in features if f["properties"]["name"] == "10m")
    lons, lats = zip(*outer["geometry"]["coordinates"][0], strict=True)
    return min(lons), min(lats), max(lons), max(lats)


class Feed:
    """One run. A source that fails keeps its earlier data and is marked as failing."""

    def __init__(
        self,
        store: Store,
        get: web.Get,
        now: datetime,
        bus_login: tuple[str, str] | None = None,
    ) -> None:
        """Start from what the last run left."""
        self.store, self.get, self.now = store, get, now
        self.bus_login = bus_login
        index = store.read("index.json") or {"updated": None, "sources": {}}
        self.sources = index["sources"]
        self.asked: set[str] = set()
        self.last = index["updated"]

    def due(self, kind: str, name: str, *, anyway: bool) -> bool:
        """Tell whether to ask a source now."""
        return anyway or is_due(kind, self.sources.get(name, {}), self.now)

    def attempt[T](self, name: str, attribution: str, ask: Callable[[], T]) -> T | None:
        """Ask one source and note how it went."""
        self.asked.add(name)
        entry = self.sources.get(name, {"updated": None, "failures": 0})
        entry = entry | {"tried": utc(self.now)}
        try:
            result = ask()
        except FAULTS:
            sys.stderr.write(f"{name} failed:\n{traceback.format_exc()}\n")
            result, entry = None, entry | {"failures": entry["failures"] + 1}
        else:
            entry = entry | {"updated": utc(self.now), "failures": 0}
        self.sources[name] = entry | {"attribution": attribution}
        return result

    def stations(self) -> list[dict]:
        """Update the stations and their history. Gives every one, shown or not."""
        old = (self.store.read("stations.json") or {"stations": []})["stations"]
        known = (self.store.read("stations-all.json") or {"stations": []})["stations"]
        new, every = [], []
        for name, source in STATIONS.items():
            found = self.attempt(name, source.ATTRIBUTION, lambda n=name: self.ask(n))
            if found is None:
                new += [station for station in old if station["source"] == name]
                every += [station for station in known if station["source"] == name]
                continue
            # why: one at a time, the files took half the run's time.
            with ThreadPoolExecutor(8) as pool:
                histories = pool.map(lambda it: self.keep(*it), found)
            for (station, _), history in zip(found, histories, strict=True):
                every.append(asdict(station) | {"source": name})
                if station.id in HIDDEN or name == "vorarlberg":
                    continue
                new.append(
                    asdict(station)
                    | {
                        "source": name,
                        "close": station.id in CLOSE_UP,
                        "latest": latest(history, self.now),
                        "week": week(history, self.now),
                    }
                )
        self.store.write("stations.json", {"stations": new})
        self.store.write("stations-all.json", {"stations": every})
        return every

    def keep(self, station: Station, readings: list[Reading]) -> dict:
        """Add the new readings to a station's history."""
        file = f"history/{station.id}.json"
        history = merge(self.store.read(file) or {}, readings, self.now)
        self.store.write(file, history)
        return history

    def ask(self, name: str) -> list[tuple[Station, list[Reading]]]:
        """Get the stations on the map with their new readings."""
        source = STATIONS[name]
        updated = self.sources.get(name, {}).get("updated")
        since = self.now - GAP
        if updated:
            since = max(since, datetime.fromisoformat(updated))
        parsed = [source.parse(raw) for raw in source.fetch(self.get, since, self.now)]
        west, south, east, north = map_bounds()
        # why: the current values come last, so they decide the station name.
        stations = {
            station.id: station
            for found, _ in parsed
            for station in found
            if station.id in ALSO
            or (west <= station.lon <= east and south <= station.lat <= north)
        }
        if not stations:
            msg = "no station lies on the map"
            raise ValueError(msg)
        return [
            (station, [r for _, found in parsed for r in found if r.station == key])
            for key, station in stations.items()
        ]

    def bulletins(self, *, anyway: bool = False) -> None:
        """Update the danger levels."""
        if not any(self.due("bulletins", name, anyway=anyway) for name in BULLETINS):
            return
        old = (self.store.read("bulletin.json") or {"regions": []})["regions"]
        new = []
        for name, (address, attribution) in BULLETINS.items():
            regions = self.attempt(
                name, attribution, lambda a=address: bulletins.parse(self.get(a))
            )
            if regions is None:
                new += [region for region in old if region["source"] == name]
            else:
                new += [region | {"source": name} for region in regions]
        self.store.write("bulletin.json", {"regions": new})

    def forecast(self, stations: list[dict], *, anyway: bool = False) -> None:
        """Update the forecast."""
        if not self.due("forecast", FORECAST, anyway=anyway):
            return
        places = self.attempt(
            FORECAST,
            openmeteo.ATTRIBUTION,
            lambda: openmeteo.parse(self.get(openmeteo.address(stations)), stations),
        )
        if places is not None:
            shown = self.store.read("stations.json") or {"stations": []}
            ids = {station["id"] for station in shown["stations"]}
            self.store.write(
                "forecast.json", {"places": [p for p in places if p["id"] in ids]}
            )
            self.store.write("forecast-all.json", {"places": places})

    def snow(self, *, anyway: bool = False) -> None:
        """Rebuild the snow depth once a day: hourly model, or else the daily one."""
        if not self.due("snow", SNOW, anyway=anyway):
            return
        today = self.now.astimezone(VIENNA).date().isoformat()
        built = (self.store.read("snow.json") or {}).get("built") == today
        if built and not anyway:
            return
        address = snowgrid.address(map_bounds(), self.now)
        depth = self.attempt(
            SNOW, snowgrid.ATTRIBUTION, lambda: snowgrid.parse(self.get(address))
        )
        if depth is None:
            return
        hourly = self.attempt(
            "snow-hourly", avalanche.ATTRIBUTION, lambda: self.hourly(depth)
        )
        if hourly:
            depth = hourly | {"day": today, "built": today}
        elif built:
            return
        shown = self.store.read("stations.json") or {"stations": []}
        try:
            depth = correct(depth, shown["stations"], self.now)
        except FAULTS:  # why: the model alone is better than an old picture.
            sys.stderr.write(f"not corrected:\n{traceback.format_exc()}\n")
        self.store.write("snow.json", depth)

    def hourly(self, daily: dict) -> dict:
        """Read the newest hourly depth on its own cells."""
        address, box = avalanche.latest(self.get(avalanche.CONFIG), self.now)
        cells = json.loads(HOURLY.read_text())
        shown = {"corners": cells["corners"], "width": cells["width"]}
        shown["cm"] = avalanche.depths(self.get(address), box, cells)
        known = [cm for cm in daily["cm"] if cm is not None]
        if sum(shown["cm"]) / len(shown["cm"]) < LEAST * sum(known) / len(known):
            msg = "the picture has far less snow than the daily model"
            raise ValueError(msg)
        if max(shown["cm"]) >= avalanche.CAP:
            places = cell_middles(daily)
            for i, place in enumerate(cell_middles(shown)):
                if shown["cm"][i] >= avalanche.CAP:
                    nearest = min(
                        range(len(places)), key=lambda j: km(places[j], place)
                    )
                    shown["cm"][i] = max(avalanche.CAP, daily["cm"][nearest] or 0)
        return shown

    def overlays(self, *, anyway: bool = False) -> None:
        """Update what the map shows hour by hour, when it is due."""
        for name, fetch in (
            (
                OVERLAYS,
                lambda: openmeteo.fetch_overlays(
                    self.get, map_bounds(), detail_boxes(), self.now
                ),
            ),
            # why: on its own, so that a fault in the clouds keeps the snow.
            (
                CLOUDS,
                lambda: openmeteo.fetch_clouds(self.get, map_bounds(), self.now),
            ),
        ):
            # why: as seldom as the forecast, the many points use up the free calls.
            if not self.due("forecast", name, anyway=anyway):
                continue
            found = self.attempt(name, openmeteo.ATTRIBUTION, fetch)
            if found is not None:
                self.store.write(f"{name}.json", found)

    def buses_due(self, today: date) -> bool:
        """Tell whether to read the bus times: the files are large, so seldom."""
        entry = self.sources.get(BUSES, {})
        if entry.get("tried", "")[:10] == utc(self.now)[:10]:
            return False
        if not entry.get("updated") or entry["failures"]:
            return True
        day = (today.month, today.day)
        age = self.now - datetime.fromisoformat(entry["updated"])
        return age >= WEEK and any(first <= day <= last for first, last in BUS_WEEKS)

    def buses(self, *, asked: bool) -> None:
        """Update the bus times when they are due, or when someone asks."""
        today = self.now.astimezone(VIENNA).date()
        if self.bus_login is None or not (asked or self.buses_due(today)):
            return
        login = self.bus_login
        stops = tomllib.loads(STOPS.read_text())["bus_stops"]
        old = self.store.read("buses.json")
        stored = date.fromisoformat(old["until"]) if old else date.min
        found = self.attempt(
            BUSES,
            buses.ATTRIBUTION,
            lambda: buses.parse(buses.fetch(*login), stops, today, stored),
        )
        if found is not None:
            self.store.write("buses.json", found)

    def update(self, *, buses_now: bool = False, anyway: bool = False) -> list[str]:
        """Do what is due. Gives the sources that have now failed for too long."""
        self.bulletins(anyway=anyway)
        self.snow(anyway=anyway)
        self.overlays(anyway=anyway)
        self.buses(asked=buses_now)
        # why: last, as its many files slow the Tirol bulletin's server.
        if any(self.due("stations", name, anyway=anyway) for name in STATIONS):
            stations = self.stations()
        else:
            stations = (self.store.read("stations-all.json") or {}).get("stations", [])
        if stations:
            self.forecast(stations, anyway=anyway)
        if not self.asked:
            return []
        index = {"updated": utc(self.now), "sources": self.sources}
        alarms = []
        today = utc(self.now)[:10]
        for name in self.asked:
            entry = self.sources[name]
            if entry["failures"] >= ALARM and entry.get("alarmed") != today:
                entry["alarmed"] = today
                alarms.append(name)
        self.store.write("index.json", index)
        return sorted(alarms)


def main() -> None:
    """Run once."""
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", nargs="?", type=Path)
    parser.add_argument(
        "--watch", action="store_true", help="fail if the timer has stopped"
    )
    parser.add_argument("--buses", action="store_true", help="read the bus times now")
    parser.add_argument("--all", action="store_true", help="ask every source now")
    args = parser.parse_args()
    now = datetime.now(UTC)
    if not (args.folder or args.all or args.buses or is_open(now)):
        sys.stdout.write("Closed for the night, from 22:00 to 04:00 in Vienna.\n")
        return
    if args.folder:
        store = Folder(args.folder)
    else:
        store = R2(os.environ["R2_ACCESS_KEY_ID"], os.environ["R2_SECRET_ACCESS_KEY"])
    username, password = (
        os.environ.get(f"MVO_{it}") for it in ("USERNAME", "PASSWORD")
    )
    bus_login = (username, password) if username and password else None
    if bus_login is None:
        sys.stdout.write("buses: left out, MVO_USERNAME or MVO_PASSWORD is missing\n")
    feed = Feed(store, web.get, now, bus_login)
    alarms = feed.update(buses_now=args.buses, anyway=args.all)
    for name, entry in feed.sources.items():
        state = f"{entry['failures']} failures" if entry["failures"] else "ok"
        sys.stdout.write(f"{name}: {state}, last updated {entry['updated']}\n")
    if args.watch and feed.last:
        # why: the night's pause is no gap.
        opened = now.astimezone(VIENNA).replace(hour=OPENS, minute=0)
        gap = now - max(datetime.fromisoformat(feed.last), opened)
        if gap > LATE:
            sys.exit(f"The timer has not started a run since {feed.last}")
    if alarms:
        sys.exit(f"No data for {ALARM} runs or more: {', '.join(alarms)}")


if __name__ == "__main__":
    main()
