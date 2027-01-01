"""A wrong unit, time or danger level would mislead someone on the mountain."""

import json
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest

from model import Reading, Station
from sources import (
    bulletins,
    buses,
    geosphere,
    openmeteo,
    snowgrid,
    tirol,
    vorarlberg,
)


def tirol_file(number: str | None, **values: object) -> bytes:
    """Write a file as avalanche.report publishes it."""
    properties = {"LWD-Nummer": number, "name": "Kapall", **values}
    point = {"coordinates": [10.24794, 47.14908, 2332.4]}
    return json.dumps(
        {"features": [{"id": "a1-b2", "geometry": point, "properties": properties}]}
    ).encode()


def test_tirol_times_become_utc_and_empty_values_are_left_out() -> None:
    """The feed gives local time with an offset."""
    raw = tirol_file(
        "SKAP2", date="2026-11-20T07:10:00+01:00", HS=30.8, LT=-2.8, OFT=-9.1, WG=None
    )
    assert tirol.parse(raw) == (
        [Station("SKAP2", "Kapall", 10.24794, 47.14908, 2332)],
        [
            Reading("SKAP2", "snowHeight", "2026-11-20T06:10Z", 30.8),
            Reading("SKAP2", "temperature", "2026-11-20T06:10Z", -2.8),
            Reading("SKAP2", "surfaceTemperature", "2026-11-20T06:10Z", -9.1),
        ],
    )


def test_snow_at_a_wind_mast_is_ignored() -> None:
    """Wind keeps those places bare, so their snow height would look too low."""
    raw = tirol_file("SKAP1", date="2026-11-20T06:10:00+00:00", HS=5, WG=46.4)
    assert [reading.field for reading in tirol.parse(raw)[1]] == ["wind"]


def test_a_time_without_a_zone_is_refused() -> None:
    """Guessing the zone could make a value look an hour newer than it is."""
    with pytest.raises(ValueError, match="no time zone"):
        tirol.parse(tirol_file("SKAP2", date="2026-11-20T07:10:00", HS=30))


def test_geosphere_wind_becomes_kmh_and_keeps_its_own_time() -> None:
    """Its fields are measured at different times, and wind comes in m/s."""
    raw = json.dumps(
        {
            "timestamps": ["2026-11-19T05:50+00:00", "2026-11-19T06:00+00:00"],
            "features": [
                {
                    "geometry": {"coordinates": [10.23, 47.13]},
                    "properties": {
                        "station": "11110",
                        "parameters": {
                            "SCHNEE": {"data": [None, None]},
                            "TL": {"data": [None, -2.1]},
                            "FF": {"data": [5.5, None]},
                        },
                    },
                }
            ],
        }
    ).encode()
    assert geosphere.parse(raw)[1] == [
        Reading("TAWES-11110", "temperature", "2026-11-19T06:00Z", -2.1),
        Reading("TAWES-11110", "wind", "2026-11-19T05:50Z", 19.8),
    ]


def bulletin(level: str) -> bytes:
    """Write a bulletin for one region of the map and one elsewhere."""
    return json.dumps(
        {
            "bulletins": [
                {
                    "publicationTime": "2026-12-22T16:00:00Z",
                    "validTime": {
                        "startTime": "2026-12-22T16:00:00Z",
                        "endTime": "2026-12-23T16:00:00Z",
                    },
                    "dangerRatings": [
                        {"mainValue": level, "elevation": {"lowerBound": "2200"}},
                        {
                            "mainValue": "low",
                            "elevation": {"upperBound": "treeline"},
                            "validTimePeriod": "later",
                        },
                    ],
                    "avalancheProblems": [
                        {"problemType": "wind_slab", "aspects": ["N", "NE"]}
                    ],
                    "regions": [
                        {"regionID": "AT-07-10", "name": "Verwall"},
                        {"regionID": "AT-07-29", "name": "Elsewhere"},
                    ],
                }
            ]
        }
    ).encode()


def test_bulletin_keeps_level_height_and_time() -> None:
    """These decide which slopes someone thinks are safe."""
    [region] = bulletins.parse(bulletin("considerable"))
    assert region.pop("geometry")["type"] == "Polygon"
    assert region == (
        {
            "id": "AT-07-10",
            "name": "Verwall",
            "published": "2026-12-22T16:00Z",
            "validFrom": "2026-12-22T16:00Z",
            "validUntil": "2026-12-23T16:00Z",
            "ratings": [
                {"level": 3, "period": "all_day", "above": 2200},
                {"level": 1, "period": "later", "below": "treeline"},
            ],
            "problems": [
                {"type": "wind_slab", "period": "all_day", "aspects": ["N", "NE"]}
            ],
        }
    )


def test_an_unknown_danger_level_is_an_error() -> None:
    """It must never be shown as no danger."""
    with pytest.raises(KeyError):
        bulletins.parse(bulletin("extreme"))


def test_a_bulletin_without_levels_says_so() -> None:
    """Showing only its problems could look like no danger."""
    raw = json.loads(bulletin("low"))
    raw["bulletins"][0]["dangerRatings"] = []
    [region] = bulletins.parse(json.dumps(raw).encode())
    assert region["ratings"] == [{"level": None, "period": "all_day"}]


def test_a_forecast_in_other_units_is_refused() -> None:
    """Wind in m/s would look almost four times too weak."""
    units = {key: unit for key, (_, unit) in openmeteo.FIELDS.items()}
    reply = {
        "elevation": 1304.0,
        "utc_offset_seconds": 0,
        "hourly_units": units,
        "hourly": {"time": ["2026-12-23T00:00"]} | {key: [1.5] for key in units},
    }
    station = {"id": "A", "name": "A", "lon": 10.2, "lat": 47.1, "elevation": 2805}
    place = openmeteo.parse(json.dumps(reply).encode(), [station])[0]
    assert (place["times"], place["wind"]) == (["2026-12-23T00:00Z"], [1.5])
    # Without the station's height a summit would get the weather of the ground below.
    assert "&elevation=2805&" in openmeteo.address([station])

    reply["hourly_units"] = units | {"wind_speed_10m": "m/s"}
    with pytest.raises(ValueError, match="other units"):
        openmeteo.parse(json.dumps(reply).encode(), [station])


def snow_file(points: list[tuple[float, float, float | None]], unit: str) -> bytes:
    """Write two days of snow depth as GeoSphere sends them. The first day is bare."""
    return json.dumps(
        {
            "timestamps": ["2026-12-20T00:00+00:00", "2026-12-21T00:00+00:00"],
            "features": [
                {
                    "geometry": {"coordinates": [lon, lat]},
                    "properties": {
                        "parameters": {"snow_depth": {"unit": unit, "data": [0, depth]}}
                    },
                }
                for lon, lat, depth in points
            ],
        }
    ).encode()


def test_new_snow_is_close_in_the_boxes_and_counts_the_right_hours() -> None:
    """A wrong span or place would promise snow that is not there."""
    now = datetime(2026, 12, 23, 9, 5, tzinfo=UTC)
    first = datetime(2026, 12, 22, tzinfo=UTC)
    times = [f"{first + timedelta(hours=i):%Y-%m-%dT%H:%M}" for i in range(144)]
    pauses: list[float] = []

    def get(url: str) -> bytes:
        """Snow 1 cm an hour, but only in the north-west corner of the map."""
        query = parse_qs(urlsplit(url).query)
        names = query["hourly"][0].split(",")
        replies = [
            {
                "utc_offset_seconds": 0,
                "hourly_units": {"snowfall": "cm"},
                "hourly": {"time": times}
                | {name: [1.0] * 144 for name in names}
                | {
                    "snowfall": [float(float(lat) > 47.19 and float(lon) < 10.02)] * 144
                },
            }
            for lat, lon in zip(
                query["latitude"][0].split(","),
                query["longitude"][0].split(","),
                strict=True,
            )
        ]
        return json.dumps(replies).encode()

    box = [[10.0, 47.19], [10.02, 47.19], [10.02, 47.2], [10.0, 47.2], [10.0, 47.19]]
    found = openmeteo.fetch_overlays(
        get, (10.0, 47.0, 10.4, 47.2), [box], now, pauses.append
    )
    assert found["time"] == "2026-12-23T09:00Z"
    assert len(found["snow"]) == len(found["hours"])
    assert len(found["snow"][0]) == 27 * 26 * len(found["heights"])
    assert (found["snow"][0][0], found["snow"][0][3]) == (3, 0)
    assert pauses == []


def test_new_snow_with_a_missing_hour_has_no_value() -> None:
    """A gap must never look like no snow."""

    def get(url: str) -> bytes:
        """Answer every point without any hour."""
        query = parse_qs(urlsplit(url).query)
        names = query["hourly"][0].split(",")
        reply = {
            "utc_offset_seconds": 0,
            "hourly_units": {},
            "hourly": {"time": []} | {name: [] for name in names},
        }
        return json.dumps([reply] * len(query["latitude"][0].split(","))).encode()

    now = datetime(2026, 12, 23, 9, tzinfo=UTC)
    bounds = (10.0, 47.0, 10.4, 47.2)
    with pytest.raises(ValueError, match="points"):
        openmeteo.fetch_overlays(lambda _: b"[]", bounds, [], now)
    found = openmeteo.fetch_overlays(get, bounds, [], now, lambda _: None)
    assert {cm for picture in found["snow"] for cm in picture} == {None}


def test_wind_far_from_the_boxes_is_asked_close_by() -> None:
    """One sheltered spot must not calm the map for kilometres around."""

    def get(url: str) -> bytes:
        """Give every point its own longitude as its wind."""
        query = parse_qs(urlsplit(url).query)
        names = query["hourly"][0].split(",")
        if "wind_gusts_10m" in names:
            assert query["cell_selection"] == ["nearest"]
        return json.dumps(
            [
                {
                    "utc_offset_seconds": 0,
                    "hourly_units": {},
                    "hourly": {"time": ["2026-12-23T09:00"]}
                    | {name: [float(lon)] for name in names},
                }
                for lon in query["longitude"][0].split(",")
            ]
        ).encode()

    now = datetime(2026, 12, 23, 9, tzinfo=UTC)
    bounds = (10.0, 47.0, 10.4, 47.2)
    found = openmeteo.fetch_overlays(get, bounds, [], now, lambda _: None)
    row = found["gust"][found["hours"].index(0)][: found["width"]]
    assert len(set(row)) == openmeteo.WIND[0]
    assert (
        max(abs(lon - (10 + (x + 0.5) * 0.4 / 27)) for x, lon in enumerate(row)) < 0.025
    )


def test_snow_depth_lies_where_it_belongs() -> None:
    """Turned or mirrored, it would show deep snow in the wrong valley."""
    cells = [
        (10 + 0.02 * x, 47 + 0.01 * y, x + y / 10) for x in range(4) for y in range(3)
    ]
    # Beyond the border there is no value, and that is not the same as no snow.
    abroad = [*cells[:-1], (10.06, 47.02, None)]
    assert snowgrid.parse(snow_file(abroad, "m")) == {
        "day": "2026-12-21",
        "corners": [(9.99, 47.025), (10.07, 47.025), (10.07, 46.995), (9.99, 46.995)],
        "width": 4,
        "cm": [20, 120, 220, None, 10, 110, 210, 310, 0, 100, 200, 300],
    }
    for broken in (
        snow_file(sorted(cells, key=lambda cell: (-cell[1], cell[0])), "m"),
        snow_file(cells, "cm"),
        snow_file([(lon, lat, None) for lon, lat, _ in cells], "m"),
    ):
        with pytest.raises(ValueError, match=r"order|came in|no snow depth"):
            snowgrid.parse(broken)


def timetable(name: str, end: str, line: str = "760") -> bytes:
    """Write a timetable with one bus just before midnight and its way back."""
    files = {
        "calendar.txt": (
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
            f"start_date,end_date\ndaily,1,1,1,1,1,0,1,20261213,{end}\n"
        ),
        "calendar_dates.txt": (
            "service_id,date,exception_type\ndaily,20261225,2\ndaily,20261226,1\n"
        ),
        "stops.txt": (
            f"stop_id,stop_name\nat:48:1:0:1,{name}\nat:48:1:0:2,{name}\nat:48:2:0:1,Lech\n"
        ),
        "routes.txt": f"route_id,route_short_name,route_type\nr,{line},700\nt,RJ,2\n",
        "trips.txt": (
            "route_id,service_id,trip_id,trip_headsign\n"
            "r,daily,there,Lech\nr,daily,back,\nt,daily,train,Wien\n"
        ),
        "stop_times.txt": (
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence,pickup_type\n"
            "there,24:10:00,24:10:00,at:48:2:0:1,10,0\n"
            "there,23:58:00,23:59:30,at:48:1:0:1,9,0\n"
            "back,07:00:00,07:00:00,at:48:2:0:1,1,0\n"
            "back,07:10:00,07:10:00,at:48:1:0:2,2,0\n"
            "train,08:00:00,08:00:00,at:48:1:0:1,1,0\n"
            "train,09:00:00,09:00:00,at:48:2:0:1,2,0\n"
        ),
    }
    raw = BytesIO()
    with ZipFile(raw, "w") as archive:
        for file, text in files.items():
            archive.writestr(file, text)
    return raw.getvalue()


def test_buses_run_on_the_right_days_and_leave_from_the_right_stops() -> None:
    """A bus that does not run, or only ends here, would leave someone standing."""
    found = buses.parse(
        [[timetable("Zürs", "20261231")], [timetable("Zuers", "20270411")]],
        {"node/1": "at:48:1", "node/9": "at:48:9"},
        date(2026, 12, 24),
    )
    # Seconds are cut off, so a bus never seems to leave later than it does.
    names = found["names"]
    assert [
        (trip["line"], trip["to"], [(names[i], at) for i, at in trip["calls"]])
        for trip in found["trips"]
    ] == [
        ("760", "Lech", [("Zürs", 23 * 60 + 59), ("Lech", 24 * 60 + 10)]),
        ("760", "Zürs", [("Lech", 7 * 60), ("Zürs", 7 * 60 + 10)]),
    ]
    # The bus back only ends here, and the second stop is in no timetable.
    assert found["stops"] == {"node/1": [(0, 0)]}
    # Not on the holiday, but on that Saturday, and not after either one ends.
    assert found["days"] == [
        tuple(f"2026-12-{day}" for day in (23, 24, 26, 27, 28, 29, 30, 31))
    ]
    assert found["until"] == "2026-12-31"


def test_a_timetable_that_has_ended_is_refused() -> None:
    """The provider once gave out last year's file after the change."""
    old = timetable("Zürs", "20261212")
    with pytest.raises(ValueError, match="ended"):
        buses.parse([[old], [old]], {}, date(2027, 1, 5))
    # Nor may it replace a copy that goes further.
    with pytest.raises(ValueError, match="ended"):
        buses.parse([[old]], {}, date(2026, 12, 1), stored=date(2027, 4, 11))


def test_rain_is_only_added_up_over_a_whole_hour() -> None:
    """A part of an hour would look like little rain."""
    rows = "".join(
        f"2026-12-23T{hour:02}:{minute:02}:00Z -0.02 0.1\n"
        for hour, minute in [(9, 0), *((9, m) for m in range(5, 60, 5)), (10, 0)]
    )
    text = "ZURS1\n[HEADER]\nfields = timestamp HS PSUM\nnodata = -999\n[DATA]\n"
    _, readings = vorarlberg.parse((text + rows).encode())
    assert [(r.field, r.time, r.value) for r in readings] == [
        ("snowHeight", "2026-12-23T09:00Z", 0),
        ("snowHeight", "2026-12-23T10:00Z", 0),
        ("precipitation", "2026-12-23T10:00Z", 1.2),
    ]
