"""Tests for fetch.py. Run: python3 -m unittest discover tests"""

import contextlib
import io
import json
import os
import tempfile
import unittest

from fetch import *  # noqa: F403  the tests exercise nearly every name in fetch.py


def collected(now):
    """The files weather/ writes, as far as the dashboard reads them."""
    at = lambda minutes: (now - timedelta(minutes=minutes)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    meta = lambda id, name, source: {"id": id, "name": name, "source": source, "lon": 10.25878, "lat": 47.14749, "elevation": 2400}
    return {
        "index.json": {
            "updated": at(0),
            "sources": {
                "tirol": {"updated": at(0), "failures": 0},
                "geosphere": {"updated": at(60), "failures": 2},
                "forecast": {"updated": at(0), "failures": 0},
            },
        },
        "stations-all.json": {
            "stations": [meta("SKAP2", "Kapall Schneestation", "tirol"), meta("TAWES-11307", "Langen am Arlberg", "geosphere"), meta("ELSE", "Else", "tirol")]
        },
        "history/SKAP2.json": {
            "snowHeight": [[at(120), 70.0], [at(60), -0.2], [at(0), 4.0]],
            "temperature": [[at(0), -3.0]],
            "newSnow24h": [[at(5 * 24 * 60), 9.0]],
        },
        "history/TAWES-11307.json": {"precipitation": [[at(0), 1.2]], "wind": [[at(0), 7.0]]},
        "forecast-all.json": {"places": [{"id": "SKAP2", "times": [at(-60)], "snowDepth": [1.5], "snowfall": [2.0], "temperature": [None]}]},
        "bulletin.json": {
            "regions": [
                {
                    "id": "AT-07-11",
                    "name": "Verwall",
                    "published": at(0),
                    "validFrom": at(0),
                    "validUntil": at(-60),
                    "ratings": [{"level": None, "period": "all_day"}, {"level": 3, "above": "treeline", "period": "all_day"}],
                    "problems": [{"type": "wet_snow", "below": 2500, "aspects": ["S"], "period": "all_day"}],
                }
            ]
        },
    }


class FetchTests(unittest.TestCase):
    def test_plausibility_checks(self):
        # plausibility: a clean station gets {}, each rule flags only its own field
        now = datetime(2026, 11, 20, 12, 30, tzinfo=TZ)
        ok = {"id": "SKAP1", "name": "Kapall Windstation", "lat": 47.14908, "lon": 10.24794, "hs": None, "lt": -4.0, "wg": 20.0, "wg_boe": 30.0, "wr": 200.0}
        ok["date"] = "2026-11-20T12:10:00+01:00"
        hk = lambda n, f, vals: {hkey(now - timedelta(hours=i)): {f: {"SKAP1": x}} for i, x in zip(range(n), vals)}  # newest first, from 12h
        hh = lambda *maps: {k: {f: m for d in maps for f, m in d.get(k, {}).items()} for d in maps for k in d}
        assert check(ok, {}, now) == {}
        assert check({**ok, "lt": -50.0, "wr": 361.0, "wg": 260.0, "wg_boe": 270.0}, {}, now) == {
            "lt": "out of range",
            "wr": "out of range",
            "wg": "out of range",
            "wg_boe": "out of range",
        }
        hl = {
            "2026-11-20T12": {"hs": {"A": 900.0, "B": 50.0}, "rh": {"A": 103.1, "B": 103.0}},
            "2026-11-20T11": {"lt": {"A": 1.0}, "flags": {"A": {"lt": "x"}}},
        }
        hour_flags(hl)  # limits per hour; stale flags of an earlier run dropped
        assert (hl["2026-11-20T12"]["flags"], "flags" in hl["2026-11-20T11"]) == ({"A": {"hs": "out of range", "rh": "out of range"}}, False)
        sn = {**ok, "id": "SKAP2", "name": "Kapall Schneestation", "lat": 47.14749, "lon": 10.25878, "hs": 50.0, "wg": None, "wg_boe": None, "wr": None}
        jh = lambda f, a, b: {"2026-11-20T12": {f: {"SKAP2": a}}, "2026-11-20T11": {f: {"SKAP2": b}}}
        assert [check(sn, jh("hs", a, b), now).get("hs") for a, b in [(50, 19), (50, 20), (50, 66), (50, 65)]] == [
            "jump",
            None,
            "jump",
            None,
        ]  # +31 / -16 jump, +30 / -15 allowed
        assert [check(sn, jh("lt", a, b), now).get("lt") for a, b in [(-4, 4.5), (-4, 4), (5, -3.5)]] == ["jump", None, "jump"]
        assert check(sn, {"2026-11-20T12": {"hs": {"SKAP2": 50}}, "2026-11-20T10": {"hs": {"SKAP2": 0}}}, now) == {}  # gap: no previous hour, no jump
        assert check(ok, hk(6, "lt", [-4.0] * 6), now) == {"lt": "stuck"}
        assert check(ok, hk(6, "lt", [-4.0] * 5 + [-4.1]), now) == {}  # 5 identical hours are not stuck
        assert check(ok, hk(6, "lt", [-4.0] * 5 + [None]), now) == {}  # a missing hour breaks the run
        assert check(ok, hh(hk(6, "wr", [200.0] * 6), hk(6, "wg", [6.0] * 6)), now) == {"wr": "stuck"}
        assert check(ok, hh(hk(6, "wr", [200.0] * 6), hk(6, "wg", [6.0] * 5 + [5.0])), now) == {}  # calm hour: a vane may rest
        assert check({**ok, "wg_boe": 19.9}, {}, now) == {"wg_boe": "gust below mean"}
        fz = hh(hk(3, "wg", [0.0] * 3), hk(3, "lt", [-1.0] * 3), hk(3, "rh", [96.0] * 3))
        frozen = {"wg": "sensor frozen?", "wg_boe": "sensor frozen?", "wr": "sensor frozen?"}
        assert (check({**ok, "wg": 0.0, "wg_boe": 0.0}, fz, now), check(ok, {**fz, "2026-11-20T10": {**fz["2026-11-20T10"], "rh": {"SKAP1": 95.0}}}, now)) == (
            frozen,
            {},
        )
        assert check(ok, {**fz, "2026-11-20T11": {**fz["2026-11-20T11"], "wg": {}}}, now) == {}  # gap in wg: not frozen
        assert check({**ok, "date": "2026-11-20T12:41:00+01:00"}, {}, now) == {f: "time in future" for f in ("lt", "wg", "wg_boe", "wr")}
        assert check({**ok, "date": "2026-11-20T12:40:00+01:00"}, {}, now) == {}
        mv = lambda **kw: check({**ok, **kw}, {}, now).get("station")
        assert mv(lon=None) == "location mismatch"  # no crash without lon
        assert (mv(lat=47.15808), mv(lat=47.15308), mv(name="X"), mv(id="NEW1")) == (
            "location mismatch",
            None,
            "location mismatch",
            "location mismatch",
        )  # 1 km / 440 m north

    def test_model_merge_and_meta(self):
        now = datetime(2026, 11, 20, 12, 30, tzinfo=TZ)
        # a fallback run (no sd/sm) must not erase earlier Open-Meteo hours
        hm = {"2026-11-20T12": {"sd": {"A": 50.0}, "mt": {"A": 1.0, "B": 2.0}}}
        merge_model(hm, {"2026-11-20T12": {"mt": {"A": -3.0}, "sd": {}}})
        assert hm == {"2026-11-20T12": {"sd": {"A": 50.0}, "mt": {"A": -3.0, "B": 2.0}}}
        # model label: the fallback keeps the earlier Open-Meteo source and issue time
        prev = {"source": "Open-Meteo", "issued": "2026-11-20T08:00+01:00", "fields": {"sd": {"source": "Open-Meteo", "issued": "2026-11-20T08:00+01:00"}}}
        om = {"source": "Open-Meteo", "issued": "2026-11-20T12:30+01:00"}
        assert model_meta(prev, None, now) == prev
        assert model_meta({"source": None, "issued": None}, {"x": {}}, now, fields={"sd"}) == {**om, "fields": {"sd": om}}
        # per-field provenance: a run relabels only the fields it provided, sd keeps its own issue time
        got = merge_model(hm, {"2026-11-20T12": {"mt": {"A": 0.0}, "sd": {}}})
        later = {"source": "Open-Meteo", "issued": "2026-11-20T12:30+01:00"}
        assert got == {"mt"} and model_meta(prev, {"x": {}}, now, fields=got) == {**later, "fields": {"sd": prev["fields"]["sd"], "mt": later}}

    def test_should_run(self):
        # should_run(): Vienna window 06:00-19:59 (winter, UTC+1), then live-data age vs max_age_min
        stale = "2026-11-22T00:00:00+00:00"
        assert not should_run(datetime(2026, 11, 23, 5, 59, tzinfo=TZ), stale, 20)
        assert not should_run(datetime(2026, 11, 23, 20, 0, tzinfo=TZ), stale, 20)
        assert should_run(datetime(2026, 11, 23, 6, 0, tzinfo=TZ), None, 20)
        n = datetime(2026, 11, 23, 19, 59, tzinfo=TZ)
        assert should_run(n, None, 20)
        assert not should_run(n, (n - timedelta(minutes=19)).isoformat(), 20)
        assert should_run(n, (n - timedelta(minutes=21)).isoformat(), 20)
        assert should_run(n, "garbage", 20)

    def test_build_from_collected_files(self):
        now = datetime(2026, 12, 23, 12, 20, tzinfo=TZ)
        previous = {"hours": {hkey(now - timedelta(days=2)): {"sm": {"SKAP2": 3.0}, "hs": {"SKAP2": 55.0}}}, "model": {"source": None, "issued": None}}
        out = build(collected(now).get, previous, now)
        snow, tawes = out["stations"]["stations"]  # a station the page does not know is left out
        assert (snow["hs"], snow["lt"], snow["n24"], snow["region"]) == (4.0, -3.0, None, "AT-07-07 Lechtaler Alpen West")  # 5-day-old value dropped
        assert (tawes["name"], tawes["wg"], tawes["flags"]) == ("Langen/Arlberg", 7.0, {"station": "location mismatch"})
        hours = out["hourly"]["hours"]
        assert [hours[hkey(now - timedelta(hours=i))]["hs"]["SKAP2"] for i in (2, 1, 0)] == [70.0, 0.0, 4.0]  # never below bare ground
        assert hours[hkey(now)]["hr"] == {"SKAP2": 4.0} and hours[hkey(now)]["pr"] == {"TAWES-11307": 1.2}
        assert hours[hkey(now + timedelta(hours=1))] == {"sd": {"SKAP2": 150.0}, "sm": {"SKAP2": 2.0}}  # metres -> cm
        assert hours[hkey(now - timedelta(days=2))] == {"sm": {"SKAP2": 3.0}, "hs": {"SKAP2": 55.0}}  # what no file reaches back to stays
        region = out["danger"]["regions"]["AT-07-11"]
        assert [(r["level"], r["bound"], r["elevation"]) for r in region["ratings"]] == [(0, None, None), (3, "above", "treeline")]
        assert region["problems"][0]["elevation"] == {"upperBound": "2500"}
        sources = out["health"]["sources"]
        assert sources["tirol"]["ok"] and not sources["tawes"]["ok"]

    def test_main_writes_files_and_keeps_the_page_without_data(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            os.chdir(tmp)
            try:
                with self.assertRaises(RuntimeError):
                    main({}.get)
                self.assertFalse(os.path.exists("data"))
                main(collected(datetime.now(TZ)).get)
                self.assertEqual(sorted(os.listdir("data")), ["danger.json", "health.json", "hourly.json", "stations.json"])
                with open("data/stations.json") as fh:
                    self.assertEqual(len(json.load(fh)["stations"]), 2)
            finally:
                os.chdir(cwd)


if __name__ == "__main__":
    unittest.main()
