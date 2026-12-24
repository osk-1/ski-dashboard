"""One source failing must never cost the others, or the data we already have."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from history import latest
from run import Feed
from store import Folder
from tests.test_sources import bulletin, tirol_file

NOW = datetime(2026, 12, 23, 9, 5, tzinfo=UTC)


class Web:
    """Answers for the providers. Anything not listed is down."""

    def __init__(self, **replies: bytes) -> None:
        """Take replies by a part of their address."""
        self.replies = replies

    def __call__(self, url: str) -> bytes:
        """Answer one request."""
        for part, reply in self.replies.items():
            if f"/{part}" in url:
                return reply
        raise ConnectionError(url)


def station_file(time: str, height: float) -> bytes:
    """Write the current values of one station."""
    return tirol_file("SKAP2", date=time, HS=height)


def test_a_source_that_fails_keeps_its_data_and_its_age(tmp_path: Path) -> None:
    """The others go on, and the third failure in a row raises the alarm."""
    store = Folder(tmp_path)
    good = station_file("2026-12-23T08:50:00+00:00", 120)
    web = Web(
        **{"weather_stations/stations": good, "bulletins/latest": bulletin("low")}
    )
    assert Feed(store, web, NOW).update() == []

    web = Web(**{"bulletins/latest": bulletin("high")})
    alarms = [
        Feed(store, web, NOW + timedelta(hours=hours)).update() for hours in (1, 2, 4)
    ]
    assert [name in alarm for alarm in alarms for name in ("tirol",)] == [
        False,
        False,
        True,
    ]
    station = store.read("stations.json")["stations"][0]
    assert station["latest"] == {"snowHeight": ["2026-12-23T08:50Z", 120.0]}
    assert station["week"] == {"snowHeight": [["2026-12-23T08:50Z", 120.0]]}
    index = store.read("index.json")
    assert index["sources"]["tirol"]["updated"] == "2026-12-23T09:05Z"
    assert index["sources"]["tirol"]["failures"] == 3
    assert index["sources"]["bulletin-tirol"]["failures"] == 0
    assert store.read("bulletin.json")["regions"][0]["ratings"][0]["level"] == 4


def test_history_grows_and_ignores_the_future(tmp_path: Path) -> None:
    """A value from tomorrow would stay the newest one for a day."""
    store = Folder(tmp_path)
    for hours, time, height in (
        (0, "2026-12-23T08:50:00+00:00", 120),
        (1, "2026-12-23T09:50:00+00:00", 125),
        (2, "2026-12-24T11:00:00+00:00", 10),
    ):
        web = Web(**{"weather_stations/stations": station_file(time, height)})
        Feed(store, web, NOW + timedelta(hours=hours)).update()
    assert store.read("history/SKAP2.json") == {
        "snowHeight": [["2026-12-23T08:50Z", 120.0], ["2026-12-23T09:50Z", 125.0]]
    }


def test_a_dead_sensor_has_no_current_value() -> None:
    """Its last snow height would look like the one of today."""
    history = {
        "snowHeight": [["2026-12-19T09:00Z", 90.0]],
        "temperature": [["2026-12-23T08:50Z", -4.0]],
    }
    assert latest(history, NOW) == {"temperature": ["2026-12-23T08:50Z", -4.0]}


def test_a_storage_fault_stops_the_run(tmp_path: Path) -> None:
    """Going on would replace two months of history with one hour."""

    class Broken(Folder):
        def read(self, name: str) -> dict | None:
            if name.startswith("history/"):
                raise ConnectionError
            return super().read(name)

        def write(self, name: str, data: dict) -> None:
            assert not name.startswith(("history/", "stations"))
            super().write(name, data)

    good = station_file("2026-12-23T08:50:00+00:00", 120)
    web = Web(**{"weather_stations/stations": good})
    with pytest.raises(ConnectionError):
        Feed(Broken(tmp_path), web, NOW).update()


def test_old_bus_faults_do_not_alarm_every_hour(tmp_path: Path) -> None:
    feed = Feed(Folder(tmp_path), Web(), NOW)
    tried = {"updated": None, "failures": 3, "tried": "2026-12-23T06:00Z"}
    feed.sources["buses"] = tried
    assert "buses" not in feed.update()


def test_the_bus_times_are_read_at_the_seasons_edges_and_after_a_fault(
    tmp_path: Path,
) -> None:
    """Old times would leave someone standing at a stop."""
    feed = Feed(Folder(tmp_path), Web(), NOW)

    def due(last: date, today: date, failures: int = 0) -> bool:
        updated = f"{last}T06:00Z"
        feed.sources["buses"] = {"updated": updated, "failures": failures}
        feed.now = datetime(today.year, today.month, today.day, 6, tzinfo=UTC)
        return feed.buses_due(today)

    # Weekly from 1 to 21 December and from 25 March to 14 April.
    assert due(date(2026, 11, 24), date(2026, 12, 1))
    assert not due(date(2026, 12, 1), date(2026, 12, 7))
    assert due(date(2027, 4, 7), date(2027, 4, 14))
    assert not due(date(2026, 12, 15), date(2026, 12, 23))
    assert not due(date(2027, 3, 1), date(2027, 3, 24))
    # A fault is tried again the next day, in any month.
    assert due(date(2026, 12, 15), date(2027, 1, 5), failures=1)
