"""Data that is collected too seldom is old when someone reads it on the mountain."""

from datetime import UTC, datetime
from pathlib import Path

from run import Feed
from schedule import is_due, is_open
from store import Folder
from tests.test_run import Web


def at(clock: str) -> datetime:
    """Give a time of 23 December, when Vienna is an hour ahead of UTC."""
    return datetime.fromisoformat(f"2026-12-23T{clock}+00:00")


def tried(clock: str, failures: int = 0) -> dict:
    """Give the note of a source asked at a time."""
    return {"tried": f"2026-12-23T{clock}Z", "failures": failures}


def test_nothing_is_collected_at_night() -> None:
    """From 22:00 to 04:00 in Vienna."""
    assert [is_open(at(clock)) for clock in ("02:59", "03:00", "20:59", "21:00")] == [
        False,
        True,
        True,
        False,
    ]


def test_stations_are_read_every_ten_minutes_by_day_and_else_hourly() -> None:
    """From 07:00 to 17:00 in Vienna."""
    assert is_due("stations", tried("08:00"), at("08:10"))
    assert not is_due("stations", tried("08:10"), at("08:19"))
    assert not is_due("stations", tried("17:00"), at("17:50"))
    assert is_due("stations", tried("17:00"), at("18:00"))


def test_the_rest_keeps_its_own_times() -> None:
    """Every four hours, every three hours and three times a day."""
    assert not is_due("bulletins", tried("12:30"), at("16:20"))
    assert is_due("bulletins", tried("12:30"), at("16:30"))
    assert not is_due("forecast", tried("03:00"), at("05:50"))
    assert is_due("forecast", tried("03:00"), at("06:00"))
    assert not is_due("snow", tried("08:00"), at("10:50"))
    assert is_due("snow", tried("08:00"), at("11:00"))
    assert is_due("snow", tried("11:00"), at("17:00"))
    assert not is_due("snow", tried("17:00"), at("20:00"))
    assert is_due("snow", tried("08:00"), datetime(2026, 12, 24, 8, tzinfo=UTC))


def test_a_failed_source_is_tried_again_after_an_hour() -> None:
    """A day without snow depth would be too long to wait."""
    assert not is_due("snow", tried("08:00", 1), at("08:30"))
    assert is_due("snow", tried("08:00", 1), at("09:00"))


def test_a_run_with_nothing_due_stores_nothing(tmp_path: Path) -> None:
    """The app takes a new time as new data."""
    store = Folder(tmp_path)
    Feed(store, Web(), at("08:00")).update()
    before = store.read("index.json")
    assert Feed(store, Web(), at("08:05")).update() == []
    assert store.read("index.json") == before
