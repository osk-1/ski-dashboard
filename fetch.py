#!/usr/bin/env python3
"""Builds the dashboard's data/*.json from the weather that weather/ collected into Cloudflare R2."""

import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Vienna")
# Feed IDs (LWD-Nummer, or feature id when none): snow stations, then wind stations
STATIONS = (
    "SAUL2",
    "SKAP2",
    "SAAU2",
    "SAGA2",
    "c9b477f0-c934-013d-99fc-5af9cc682f9b",
    "KDIA2",
    "SARE2",
    "KSIN2",
    "KSPI2",
    "IPIS2",
    "aea1a765-2cff-3a00-bb88-3cfed1dfd875",
    "SKAP1",
    "SAGA1",
    "SAAU1",
    "KSIN1",
    "KDIA1",
    "SAYO1",
    "SARE1",
    "KGRO1",
    "IPIS1",
)
HOURLY_DAYS = 7
MFIELDS = ("pm", "sm", "mt", "sd", "mw", "mg", "md")  # model fields
HFIELDS = ("lt", "oft", "rh", "hs", "hr", "pr", "pm", "sm", "mt", "wg", "wg_boe", "wr", "sd", "mw", "mg", "md")  # per-hour maps in hourly.json
MEASURED = ("lt", "oft", "rh", "hs", "wg", "wg_boe", "wr")  # what makes a Tirol hour "present" (not model, not derived)
WIND = ("SKAP1", "SAGA1", "SAAU1", "KSIN1", "KDIA1", "SAYO1", "SARE1", "KGRO1", "IPIS1")
TAWES = {
    "TAWES-11311": "snow",
    "TAWES-11110": "wind",
    "TAWES-11307": "snow",
}  # GeoSphere station id: type
VOR = {"VOR-ZURS1": "snow", "VOR-LECA1": "snow", "VOR-LECH1": "snow", "VOR-LANG1": "snow", "VOR-ALBO2": "snow", "VOR-VALL1": "wind"}
# micro-region of each station, as the feeds reported it on 2026-11-20; TAWES has none
REGIONS = {
    "KSIN1": "AT-07-11 Verwallgruppe Ost",
    "SKAP2": "AT-07-07 Lechtaler Alpen West",
    "SKAP1": "AT-07-07 Lechtaler Alpen West",
    "KSIN2": "AT-07-11 Verwallgruppe Ost",
    "KSPI2": "AT-07-11 Verwallgruppe Ost",
    "SAGA1": "AT-07-10 Verwallgruppe Mitte",
    "SAGA2": "AT-07-10 Verwallgruppe Mitte",
    "SAYO1": "AT-07-07 Lechtaler Alpen West",
    "IPIS2": "AT-07-10 Verwallgruppe Mitte",
    "SAAU2": "AT-07-10 Verwallgruppe Mitte",
    "aea1a765-2cff-3a00-bb88-3cfed1dfd875": "AT-07-11 Verwallgruppe Ost",
    "SAAU1": "AT-07-10 Verwallgruppe Mitte",
    "KDIA2": "AT-07-11 Verwallgruppe Ost",
    "c9b477f0-c934-013d-99fc-5af9cc682f9b": "AT-07-10 Verwallgruppe Mitte",
    "SARE2": "AT-07-10 Verwallgruppe Mitte",
    "IPIS1": "AT-07-10 Verwallgruppe Mitte",
    "KDIA1": "AT-07-11 Verwallgruppe Ost",
    "SAUL2": "AT-07-07 Lechtaler Alpen West",
    "KGRO1": "AT-07-11 Verwallgruppe Ost",
    "SARE1": "AT-07-10 Verwallgruppe Mitte",
    "VOR-ALBO2": "AT-08-04",
    "VOR-LANG1": "AT-08-03-02",
    "VOR-LECA1": "AT-08-03-02",
    "VOR-LECH1": "AT-08-03-02",
    "VOR-VALL1": "AT-08-03-01",
    "VOR-ZURS1": "AT-08-03-01",
}
# collected field -> the page's name
NAMES = {
    "snowHeight": "hs",
    "newSnow24h": "n24",
    "snowChange24h": "hsd24",
    "temperature": "lt",
    "surfaceTemperature": "oft",
    "humidity": "rh",
    "precipitation": "pr",
    "wind": "wg",
    "gust": "wg_boe",
    "windDirection": "wr",
}
# forecast field -> the page's model field (sd: the collector gives metres, the page shows cm)
MODEL = {"precipitation": "pm", "snowfall": "sm", "temperature": "mt", "snowDepth": "sd", "wind": "mw", "gust": "mg", "windDirection": "md"}
# the collector's source names -> the names in health.json
SOURCES = {
    "tirol": ("tirol",),
    "tawes": ("geosphere",),
    "vorarlberg": ("vorarlberg",),
    "model": ("forecast",),
    "bulletins": ("bulletin-tirol", "bulletin-vorarlberg"),
}
CREDIT = "Euregio avalanche.report, LWD Vorarlberg"
# Plausibility checks (flag only, never change a value); thresholds to tune. rh up to 103: saturated sensors read 100–103
LIMITS = {"hs": (0, 800), "lt": (-45, 35), "oft": (-45, 35), "wg": (0, 250), "wg_boe": (0, 250), "wr": (0, 360), "rh": (0, 103)}  # -> "out of range"
JUMP = {"hs": (-15, 30), "lt": (-8, 8)}  # allowed change latest hour vs hour before -> "jump"
STUCK_HOURS, STUCK_WIND = 6, 5  # identical lt (wr: while wg > 5 km/h) for 6 consecutive hours -> "stuck"
FROZEN_HOURS = 3  # wg == 0 for 3 latest hours while lt < 0 and rh > 95 -> "sensor frozen?"
FUTURE = timedelta(minutes=10)  # measurement time this far ahead of the run -> "time in future"
LOCATION_M = 500  # farther from REFERENCE, or another name -> flags["station"] = "location mismatch"
VALUES = ("hs", "n24", "hsd24", "lt", "wg", "wg_boe", "wr")  # measured value fields of a station dict
# id: (name, lat, lon) as the feeds reported them on 2026-11-20 (TAWES: GeoSphere's coordinates)
REFERENCE = {
    "KSIN1": ("Kappl Kapplerkopf", 47.06064, 10.3255),
    "SKAP2": ("Kapall Schneestation", 47.14749, 10.25878),
    "SKAP1": ("Kapall Windstation", 47.14908, 10.24794),
    "KSIN2": ("Kappl Sinsenergampen", 47.06064, 10.34034),
    "KSPI2": ("Kappl Spidur Alpe", 47.09232, 10.4119),
    "SAGA1": ("Gampberg Windstation", 47.10991, 10.27761),
    "SAGA2": ("Gampberg Schneestation", 47.11174, 10.27135),
    "SAYO1": ("Osthangbahn Young", 47.13324, 10.22553),
    "IPIS2": ("Pischgraben", 47.0182, 10.26762),
    "SAAU2": ("Äußere Rendlalpe", 47.1297, 10.31545),
    "aea1a765-2cff-3a00-bb88-3cfed1dfd875": ("Ganatschalm", 47.1377, 10.3968),
    "SAAU1": ("Hochkar", 47.11424, 10.31372),
    "KDIA2": ("Dias", 47.07911, 10.34524),
    "c9b477f0-c934-013d-99fc-5af9cc682f9b": ("Kartellboden-Damm", 47.06999, 10.26469),
    "SARE2": ("Rendl Riffel 1", 47.07774, 10.2662),
    "IPIS1": ("Madleinkopf", 47.01712, 10.24878),
    "KDIA1": ("Lattejoch", 47.08458, 10.3386),
    "SAUL2": ("Ulmerhütte", 47.14702, 10.21192),
    "KGRO1": ("Kappl Großgfallkopf", 47.10168, 10.40883),
    "SARE1": ("Salzboden", 47.10168, 10.26708),
    "TAWES-11110": ("Galzig", 47.12972, 10.23028),
    "TAWES-11307": ("Langen/Arlberg", 47.13167, 10.12333),
    "TAWES-11311": ("St. Anton (Tal)", 47.13139, 10.26667),
    "VOR-ALBO2": ("Albona", 47.1317, 10.17122),
    "VOR-LANG1": ("Langen Blasegg", 47.14059, 10.11794),
    "VOR-LECA1": ("Lech/Arlberg", 47.21, 10.14083),
    "VOR-LECH1": ("Lech Kriegerhorn", 47.2142, 10.11432),
    "VOR-VALL1": ("Valluga (Radar)", 47.1575, 10.21278),
    "VOR-ZURS1": ("Zürs Hexenboden", 47.17359, 10.17078),
}


def num(v):
    return None if v is None else round(float(v), 1)


def vienna(s):
    return datetime.fromisoformat(s).astimezone(TZ).isoformat()


def add(maps, id, **vals):
    for k, v in vals.items():
        if v is not None:
            maps[k][id] = v


def hkey(t):
    return t.astimezone(TZ).strftime("%Y-%m-%dT%H")


def hs_rise(hours, ids):
    """hr[id] at k = positive HS change from the hour before (0 when it fell or stayed); only where both hours have hs."""
    for k, v in hours.items():
        prev = hours.get(hkey(datetime.strptime(k, "%Y-%m-%dT%H").replace(tzinfo=TZ).astimezone(timezone.utc) - timedelta(hours=1)), {}).get("hs", {})
        hr = {id: num(max(0.0, x - prev[id])) for id, x in v.get("hs", {}).items() if id in ids and id in prev}
        if hr:
            v["hr"] = hr


def prune_hours(hours, now):
    cutoff = hkey(now.astimezone(timezone.utc) - timedelta(days=HOURLY_DAYS))  # keys sort lexicographically; future model hours stay
    return {k: v for k, v in hours.items() if k >= cutoff}


def series(hours, f, id, t, n):
    """Values of f for id at the n hours ending at t's hour, newest first (None where missing); steps in UTC (DST-safe)."""
    t = t.astimezone(timezone.utc)
    return [hours.get(hkey(t - timedelta(hours=i)), {}).get(f, {}).get(id) for i in range(n)]


def dist_m(a, b):
    """Haversine distance in metres between (lat, lon) pairs."""
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def check(st, hours, now):
    """{field|"station": reason} for one station dict; flags only, never changes a value. Jump/stuck/frozen read the measured hourly series ending at the field's own measurement hour."""
    id, fl = st["id"], {}
    at = {f: datetime.fromisoformat(x) for f in VALUES if (x := (st.get("dates") or {}).get(f) or st.get("date"))}
    for f, t in at.items():
        if st.get(f) is not None and t > now + FUTURE:
            fl[f] = "time in future"
    for f, (lo, hi) in LIMITS.items():
        if st.get(f) is not None and not lo <= st[f] <= hi:
            fl.setdefault(f, "out of range")
    for f, (fall, rise) in JUMP.items():
        a, b = series(hours, f, id, at[f], 2) if f in at else (None, None)
        if a is not None and b is not None and not fall <= a - b <= rise:
            fl.setdefault(f, "jump")
    for f in ("lt", "wr"):
        if f in at:
            v, w = series(hours, f, id, at[f], STUCK_HOURS), series(hours, "wg", id, at[f], STUCK_HOURS)
            if v[0] is not None and v.count(v[0]) == STUCK_HOURS and (f == "lt" or all(x is not None and x > STUCK_WIND for x in w)):
                fl.setdefault(f, "stuck")
    if st.get("wg") is not None and st.get("wg_boe") is not None and st["wg_boe"] < st["wg"]:
        fl.setdefault("wg_boe", "gust below mean")
    if "wg" in at:
        wg, lt, rh = (series(hours, f, id, at["wg"], FROZEN_HOURS) for f in ("wg", "lt", "rh"))
        if all(w == 0 and c is not None and c < 0 and r is not None and r > 95 for w, c, r in zip(wg, lt, rh)):
            for f in ("wg", "wg_boe", "wr"):
                fl.setdefault(f, "sensor frozen?")
    ref = REFERENCE.get(id)
    if not ref or ref[0] != st.get("name") or st.get("lat") is None or st.get("lon") is None or dist_m(ref[1:], (st["lat"], st["lon"])) > LOCATION_M:
        fl["station"] = "location mismatch"
    return fl


def hour_flags(hours):
    """hours[k]["flags"] = {id: {field: "out of range"}} (limit checks only), recomputed each run."""
    for v in hours.values():
        fl = {}
        for f, (lo, hi) in LIMITS.items():
            for id, x in v.get(f, {}).items():
                if not lo <= x <= hi:
                    fl.setdefault(id, {})[f] = "out of range"
        v.pop("flags", None)
        if fl:
            v["flags"] = fl


def model_meta(prev, model, now, source="Open-Meteo", fields=()):
    """hourly.json "model": a run that got model hours labels them with its source and time (source/issued = the latest run) and
    records that source and time for each field it provided (fields); no model (failure) keeps the previous label."""
    if not model:
        return prev
    mark = {"source": source, "issued": now.isoformat(timespec="minutes")}
    return {**mark, "fields": {**prev.get("fields", {}), **{f: dict(mark) for f in fields}}}


def merge_model(hours, model):
    """This run's model values replace earlier ones at the same hours, field by field. Returns the fields this run provided."""
    got = {f for maps in (model or {}).values() for f, m in maps.items() if m}
    for k, maps in (model or {}).items():
        for f, m in maps.items():
            hours.setdefault(k, {}).setdefault(f, {}).update(m)
    return got


def should_run(now, live_updated, max_age_min):
    """True inside Vienna 06:00-19:59 when the live data is missing, unreadable or older than max_age_min."""
    if not 6 <= now.astimezone(TZ).hour < 20:
        return False
    try:
        return now - datetime.fromisoformat(live_updated) > timedelta(minutes=max_age_min)
    except (TypeError, ValueError):  # None, garbage or naive timestamp: treat as stale
        return True


def station(meta, history, now):
    """One stations.json entry from a station's collected history; a sensor silent for three days has no value."""
    id = meta["id"]
    ref = REFERENCE[id]
    kind = TAWES.get(id) or VOR.get(id) or ("wind" if id in WIND else "snow")
    oldest = now - timedelta(days=3)
    at, values = {}, dict.fromkeys(VALUES)
    for field, name in NAMES.items():
        if name in VALUES and history.get(field):
            when, value = history[field][-1][:2]
            if datetime.fromisoformat(when) >= oldest and (kind == "snow" or name not in ("hs", "n24", "hsd24")):
                at[name], values[name] = vienna(when), max(0.0, value) if name == "hs" else value
    date = max(at.values(), key=datetime.fromisoformat, default=None)
    out = {
        "id": id,
        "uuid": id,
        # the reference name: GeoSphere's own names differ from the page's
        "name": ref[0] if id in TAWES else meta["name"],
        "region": REGIONS.get(id),
        "type": kind,
        "lon": round(meta["lon"], 5),
        "lat": round(meta["lat"], 5),
        "alt": int(meta["elevation"]),
        **values,
        "date": date,
    }
    if id in TAWES:
        out["dates"] = {f: t for f, t in at.items() if t != date}
    return out


def measured_hours(histories, types, now):
    """{local hour key: {field: {id: value}}} of the last HOURLY_DAYS; the collector keeps one value per hour."""
    oldest = now - timedelta(days=HOURLY_DAYS)
    hours = {}
    for id, history in histories.items():
        for field, name in NAMES.items():
            if name not in MEASURED + ("pr",) or (name == "hs" and types[id] != "snow"):
                continue
            for when, value, *_ in history.get(field, []):
                t = datetime.fromisoformat(when)
                if t >= oldest:
                    add(hours.setdefault(hkey(t), {f: {} for f in HFIELDS}), id, **{name: max(0.0, value) if name == "hs" else value})
    return {k: {f: m for f, m in v.items() if m} for k, v in hours.items()}


def model_hours(places, ids):
    """forecast-all.json places -> {hour key: {field: {id: value}}} for the dashboard's stations."""
    model = {}
    for p in places:
        if p["id"] not in ids:
            continue
        for field, name in MODEL.items():
            for when, value in zip(p["times"], p.get(field, [])):
                if value is not None:
                    value = num(value * 100) if name == "sd" else num(value)
                    model.setdefault(hkey(datetime.fromisoformat(when)), {}).setdefault(name, {})[p["id"]] = value
    return model


def danger(regions, ids):
    """bulletin.json regions -> danger.json regions for the stations' micro-regions."""
    out = {}
    for r in regions:
        if r["id"] not in ids or r["id"] in out:
            continue
        limit = lambda x: {k: str(x[n]) for n, k in (("above", "lowerBound"), ("below", "upperBound")) if n in x}
        out[r["id"]] = {
            "name": r["name"],
            "published": r["published"],
            "valid_start": r["validFrom"],
            "valid_end": r["validUntil"],
            "ratings": [
                {
                    "level": x["level"] or 0,
                    "bound": "below" if "below" in x else "above" if "above" in x else None,
                    "elevation": next(iter(limit(x).values()), None),
                    "period": x["period"],
                }
                for x in r["ratings"]
            ],
            "problems": [{"type": p["type"], "elevation": limit(p) or None, "aspects": p["aspects"]} for p in r["problems"]],
        }
    return out


def health_sources(sources):
    out = {}
    for name, collected in SOURCES.items():
        failed = [f"{c} failed {sources[c]['failures']} times in a row" for c in collected if sources.get(c, {}).get("failures")]
        out[name] = {"ok": not failed, "error": "; ".join(failed) or None, "detail": None}
    out["model"]["detail"] = "Open-Meteo"
    return out


def build(read, previous, now):
    """read(name) -> a collected file or None; previous: the live hourly.json (hours older than the collected files reach back).
    -> {file name: content}. Raises when there is nothing to show, so that the live page is kept."""
    index, listed = read("index.json"), read("stations-all.json")
    metas = [m for m in (listed or {}).get("stations", []) if m["id"] in REFERENCE]
    if not index or not metas:
        raise RuntimeError("the collector has written no stations")
    histories = {m["id"]: read(f"history/{m['id']}.json") or {} for m in metas}
    stations = [station(m, histories[m["id"]], now) for m in metas]
    types = {s["id"]: s["type"] for s in stations}
    # the last run's hours stay where the histories do not reach back; collected values replace them
    hours = previous.get("hours", {})
    for k, maps in measured_hours(histories, types, now).items():
        for field, values in maps.items():
            hours.setdefault(k, {}).setdefault(field, {}).update(values)
    model = model_hours((read("forecast-all.json") or {}).get("places", []), set(types))
    issued = index["sources"].get("forecast", {}).get("updated")
    meta = previous.get("model") or {"source": None, "issued": None}
    if issued:
        meta = model_meta(meta, model, datetime.fromisoformat(issued).astimezone(TZ), fields=merge_model(hours, model))
    hs_rise(hours, set(STATIONS))
    hours = {k: {f: m for f, m in v.items() if m} for k, v in prune_hours(hours, now).items()}  # empty maps omitted
    for st in stations:
        st["flags"] = check(st, hours, now)
    hour_flags(hours)
    updated = datetime.fromisoformat(index["updated"]).astimezone(TZ).isoformat(timespec="minutes")
    out = {
        "stations": {"updated": updated, "stations": stations},
        "hourly": {"model": meta, "hours": hours},
        "health": {
            "run": updated,
            "sources": health_sources(index["sources"]),
            "flagged": [{"id": s["id"], "name": s["name"], "field": f, "reason": r} for s in stations for f, r in s["flags"].items()],
            "offline": [
                {"id": s["id"], "name": s["name"], "last": s["date"]}
                for s in stations
                if not s["date"] or datetime.fromisoformat(s["date"]) < now - timedelta(hours=24)
            ],
        },
    }
    regions = danger((read("bulletin.json") or {}).get("regions", []), {r.split()[0] for r in REGIONS.values()})
    if regions:
        out["danger"] = {"source": CREDIT, "regions": regions, "generated": updated}
    return out


def main(read=None):
    if read is None:
        sys.path.insert(0, str(Path(__file__).parent / "weather"))
        from store import R2  # needs boto3: run with `uv run --project weather`

        read = R2(os.environ["R2_ACCESS_KEY_ID"], os.environ["R2_SECRET_ACCESS_KEY"]).read
    try:
        with open("data/hourly.json") as fh:
            previous = json.load(fh)
    except (FileNotFoundError, ValueError) as e:
        print("no earlier hourly.json:", e, file=sys.stderr)
        previous = {}
    out = build(read, previous, datetime.now(TZ))
    os.makedirs("data", exist_ok=True)
    for name, content in out.items():
        with open(f"data/{name}.json.tmp", "w") as fh:
            json.dump(content, fh, sort_keys=True, separators=(",", ":"))
    for name in out:  # written together at the end: a crash mid-run must not leave new stations beside old hourly data
        os.replace(f"data/{name}.json.tmp", f"data/{name}.json")
    print(f"{len(out['stations']['stations'])} stations, {len(out['hourly']['hours'])} hours")


if __name__ == "__main__":
    if sys.argv[1:] == ["--gate"]:  # workflow Gate step: prints true/false, never fetches
        try:
            with open("/tmp/live.json") as fh:
                live = json.load(fh)["updated"]
        except Exception:
            live = None  # missing or unreadable live data counts as stale
        print("true" if should_run(datetime.now(timezone.utc), live, int(os.environ["MAX_AGE_MIN"])) else "false")
        sys.exit(0)
    main()
