# Arlberg Snow Depth

Snow height at the Lawinenwarndienst Tirol and Vorarlberg (plus three GeoSphere Austria) weather stations around St. Anton / Rendl and Lech / Zürs,
with history and a 7-day forecast.

Live page: https://osk-1.github.io/ski-dashboard/

## How it works

1. A GitHub Actions workflow (`.github/workflows/fetch.yml`) collects the weather into Cloudflare R2 (job `collect`, see [Weather](#weather-for-the-3d-map)) and then builds `data/` from it with `fetch.py` and publishes it to GitHub Pages (job `deploy`, no data commits). This page asks no weather provider itself. It is rebuilt 06:00–19:59 Vienna time when its data is over 20 min old (GitHub's own cron at `:07`/`:37` is the backup, when over 50 min old), and on every push to `main`. Hours that the collected history does not reach back to are kept from the live `hourly.json`. Files:
   - `stations.json`: `updated` (time of the run) and `stations`, the current readings per station (see below)
   - `hourly.json`: `{"model": {source, issued, fields: {field: {source, issued}}}, "hours": {hour: {field: {stationId: value}}}}`, the last 7 days hour by hour plus model hours through the end of the forecast (written compactly, null values and empty maps omitted, keys older than 7 days pruned). `hour` is local Vienna time `YYYY-MM-DDTHH`. A measured value is the last one the collector saw within that hour; precipitation at HH is the sum of the hour ending at HH:00, missing if any part is missing. Fields: `lt` air temp °C, `oft` snow surface temp °C (Tirol `OFT`), `rh` relative humidity % (Tirol `RH`, TAWES `RF`, Vorarlberg `RH`), `hs` snow height cm, `hr` HS rise cm (positive hourly change of `hs`, 0 when it fell or stayed, only for Tirol stations, which have no precipitation gauge), `pr` measured precipitation mm (TAWES `RR`, Vorarlberg `PSUM`), `pm` model precipitation mm, `sm` model snowfall cm, `mt` model 2 m temperature °C, `sd` model snow depth cm, `mw` model mean wind km/h (10 m), `mg` model gusts km/h, `md` model wind direction ° (from), `wg`/`wg_boe`/`wr` as in `stations.json`. Model fields come from the collector's Open-Meteo forecast (every 3 h) and replace earlier model values at the same hours, field by field; `model.source` is `Open-Meteo`, `model.issued` the time the forecast was fetched, and `model.fields` the same pair per field. Missing model values are omitted (no value, not 0). `hours[hour].flags` is `{stationId: {field: "out of range"}}`, the limit checks (see Plausibility below) of that hour, recomputed each run.
   - `health.json`: `run` (time of the last collector run), `sources` (`tirol`, `tawes`, `vorarlberg`, `model`, `bulletins`, each `{ok, error, detail}`: `ok` false and `error` how often the source has failed in a row; `detail` names the forecast source), `flagged` (every station flag as `{id, name, field, reason}`) and `offline` (stations whose newest measurement is older than 24 h, `{id, name, last}`)
   - `danger.json`: `source`, `generated` and `regions`, the avalanche danger per region (`AT-07-07`, `AT-07-10`, `AT-07-11`, and from the Vorarlberg bulletin `AT-08-03-01`, `AT-08-03-02`, `AT-08-04`): `ratings` (`level` 0–5, `bound` above/below/null, `elevation`, `period`), `problems` (`type`, `elevation`, `aspects`), `name`, `published`, `valid_start`/`valid_end`. Outside the season it holds the last bulletin of the previous winter; the page marks that as not current. The Vorarlberg bulletin 404s until its first bulletin of the season (usually early December); a bulletin that fails keeps its regions from the last run
2. GitHub Pages serves `index.html`, which reads `stations.json`, `hourly.json`, `danger.json`, `regions.json` and `health.json`.

   Layout: on phones (width up to 820 px, or a landscape phone up to 500 px high) the bottom sheet is the only layout: the map fills the screen and the page scrolls over it as a sheet (glance, summary, tabbed charts with one shared 24 h / 72 h / 7 d switch); tapping a station opens its card, Open charts raises the sheet. Wider screens get the desktop page. There is no full-screen mode and no `?sheet` switch.

To record now: Actions tab → "Record snow data" → Run workflow, tick `force`.

### Setup (repo owner)

1. Settings → Pages → Source: **GitHub Actions**.
2. Fine-grained personal access token: repository access only `osk-1/ski-dashboard`, permission Actions: Read and write, with an expiry (note the renewal date).
3. External scheduler (e.g. cron-job.org, timezone Europe/Vienna) job `*/10 4-21 * * *`: `POST https://api.github.com/repos/osk-1/ski-dashboard/actions/workflows/fetch.yml/dispatches` with headers `Authorization: Bearer <token>`, `Accept: application/vnd.github+json` and body `{"ref":"main"}`. The dashboard itself still only updates 06:00–20:00 and when its data is over 20 min old.
   Add a second job, weekly, `PUT https://api.github.com/repos/osk-1/ski-dashboard/actions/workflows/fetch.yml/enable` with the same headers (no body). GitHub disables scheduled workflows in public repositories after 60 days without repository activity, and data commits are not made, so a quiet summer counts; this job keeps the workflow enabled. Put the token's expiry date in a calendar too.

## Weather for the 3D map

`weather/` collects the weather for [arlberg-map](https://github.com/osk-1/arlberg-map) and writes it to its private Cloudflare R2 bucket (`arlberg-weather`). It is the `collect` job of `fetch.yml`, so the same scheduler starts it. `weather/schedule.py` holds what is due when, in Vienna time:

| Data | When |
|---|---|
| Station readings | every 10 min 07:00–17:00, else hourly |
| Avalanche bulletins | 05:30, 09:30, 13:30, 17:30, 21:30 |
| Forecast and map overlays | every 3 h from 04:00 |
| Snow depth | 07:00; 12:00 and 18:00 only if the hourly model was not read that day |
| Bus times | once a week around the season's changes |

Nothing is collected from 22:00 to 04:00. A source that fails is tried again after an hour (stations: next slot); the third failure in a row fails the run, then once a day.

Setup: repository secrets `WEATHER_R2_ACCESS_KEY_ID`, `WEATHER_R2_SECRET_ACCESS_KEY` (an R2 token for that bucket only), `MVO_USERNAME`, `MVO_PASSWORD` (bus times). Run logs of this public repository are public. To test on a branch: Actions → "Record snow data" → Run workflow on that branch, which reads every source and stores nothing.

`snow.json` holds the snow depth in `cm`, rebuilt once a day from the hourly `snow-height` picture of avalanche.report (GeoSphere's model, used with permission given to Oscar by phone, 25 December 2026; `weather/sources/avalanche.py`). The picture stops at 250 cm. If it is missing, over 6 hours old or nearly empty, the daily SNOWGRID model stands in until a later slot reads it. When at least three stations have a fresh value, a `corrected` copy is moved towards them (`weather/correct.py`), with the stations' day in `stations`. `weather/heights.json` (SNOWGRID's cells) and `weather/hourly_cells.json` (the picture's cells) hold the mean ground height of each cell and must be made again if the cells change.

The app in arlberg-map reads these files, so a change of their format needs a pull request there too.

```bash
cd weather && uv run pytest && uv run python run.py build
```

## Stations

A fixed list (`REFERENCE` in `fetch.py`, 11 snow + 9 wind stations: Ulmerhütte, Kapall, Äußere Rendlalpe, Gampberg,
Kartellboden-Damm, Dias, Rendl Riffel 1, Kappl Sinsenergampen, Kappl Spidur Alpe, Pischgraben, Ganatschalm (snow);
Kapall, Gampberg, Hochkar, Kappl Kapplerkopf, Lattejoch, Osthangbahn Young, Salzboden, Kappl Großgfallkopf, Madleinkopf (wind); Kaisers, Zürs village, Gauderkopf and Albonagrat are not shown); a station the collector has not seen is left out.
St. Anton (Tal), Galzig and Langen/Arlberg come from GeoSphere TAWES instead (`id` `TAWES-<id>`, `region` null; Galzig is wind-only, no snow gauge).
Zürs Hexenboden, Lech/Arlberg, Lech Kriegerhorn, Langen Blasegg, Albona (snow) and Valluga (wind) come from LWD Vorarlberg (`VOR_IDS`, `id` `VOR-<shortName>`, `region` = micro-region such as `AT-08-03-01`; `n24` is always null).
Fields per station in `stations.json`: `id, uuid, name, region, type` (`snow`/`wind`), `lon, lat, alt`,
`hs` (snow height cm), `n24` (new snow 24 h cm), `hsd24` (HS change 24 h cm), `lt` (air temp °C),
`wg` (mean wind km/h), `wg_boe` (gust km/h), `wr` (wind direction °), `date` (measurement time, Vienna ISO with offset), `flags`.
Missing values are `null`. TAWES stations also have `dates` (`{field: time}`, only for fields measured at another time than `date`,
which is the newest; GeoSphere staggers its parameters); a value's age is `dates[field]` or else `date`.
When a source fails, its stations keep their last values (old `date` included), so they age instead of vanishing; a value older than three days is dropped.

### Plausibility

`flags` is `{field: reason}` (empty `{}` when clean); values are never changed, only flagged. Thresholds are constants at the top of `fetch.py`.
`reason` is one of: `out of range` (`hs` 0–800 cm, `lt`/`oft` −45…+35 °C, `wg`/`wg_boe` 0–250 km/h, `wr` 0–360, `rh` 0–103 %, as saturated sensors read 100–103),
`jump` (`hs` +30 / −15 cm or `lt` ±8 °C from the hour before, in `hourly.json`), `stuck` (`lt` identical for 6 consecutive hours, `wr` too while `wg` > 5 km/h in all of them),
`gust below mean` (on `wg_boe` when `wg_boe < wg`), `sensor frozen?` (on `wg`, `wg_boe`, `wr` when `wg` is 0 for the 3 latest hours with `lt` < 0 and `rh` > 95),
`time in future` (on every value whose measurement time is more than 10 min after the run). `flags.station` = `location mismatch` when the station is more than 500 m
from, or named differently than, its entry in `REFERENCE` (or has none). Jump, stuck and frozen use the station's measured hourly series ending at that field's measurement hour.

## Data sources

The station, bulletin and forecast rows are fetched by `weather/`, not by the page.

| Data | Source |
|---|---|
| Stations, snow height (HS) | `https://static.avalanche.report/weather_stations/stations.geojson` |
| History | hourly archive `https://static.avalanche.report/weather_stations/<UTC YYYY-MM-DD_HH>-00_stations.geojson` |
| St. Anton valley (TAWES 11311, snow + wind), Langen/Arlberg (TAWES 11307, snow + wind) and Galzig (TAWES 11110, wind/temperature only, no snow gauge) | GeoSphere Austria Data Hub `https://dataset.api.hub.geosphere.at/v1/station/{current,historical}/tawes-v1-10min` (CC BY 4.0); ids `TAWES-<id>`, m/s converted to km/h; hourly history comes from the historical endpoint |
| Lech / Zürs stations (Vorarlberg) | LWD Vorarlberg `https://lawinen.at/smet/vor/stations_vor.geojson` (the feed the station map at at-08.lawinen-warnung.eu reads; HS m, TA K, VW m/s, converted to cm/°C/km/h); hourly history from the weekly SMET files `https://lawinen.at/smet/vor/woche/<shortName>.smet.gz` (7 days of 5-min values). No licence is stated; the page credits the LWD Vorarlberg |
| Hourly history (`hourly.json`) | Tirol hourly archive (above) and live `stations.geojson`; TAWES historical 10-min (`TL,RF,RR,SCHNEE,FF,FFX,DD`); Vorarlberg weekly SMET 5-min (`TA RH HS PSUM VW VW_MAX DW`, `RH` 0–1 converted to %); Open-Meteo hourly `snow_depth,snowfall,precipitation,temperature_2m,wind_speed_10m,wind_gusts_10m,wind_direction_10m` (7 forecast days, one request) |
| Avalanche danger | Euregio CAAMLv6 bulletin `https://static.avalanche.report/bulletins/latest/EUREGIO_en_CAAMLv6.json` and LWD Vorarlberg `https://static.lawinen-warnung.eu/bulletins/latest/AT-08_en_CAAMLv6.json` (same format) |
| Map relief | Leaflet 1.9.4 (cdnjs) with Esri World Hillshade tiles `https://server.arcgisonline.com/ArcGIS/rest/services/Elevation/World_Hillshade/MapServer` (loaded in the browser; the map falls back to flat if they fail) |
| Modelled weather (map overlays) | GeoSphere Austria model output as published by avalanche.report: `https://static.avalanche.report/zamg_meteo/overlays/<param>/config.json` and `…/{YYYY}/{YYYY-MM-DD}/{YYYY-MM-DD}_{HH}-00_<param>[_{6h…72h}].gif` (`.png` alongside holds the values, grey, R = G = B). One overlay at a time, loaded in the browser only when selected. The hourly ones (`temp`, `wind`, `gust`, `snow-height`) animate a time window: buttons −24 … +48 h (Now = one static frame), keyframes every 1/1/2/3/6 h (at most 9), a button is disabled when the data does not cover its whole window; a config older than 30 min is fetched again on the next pick; cross-faded in the browser (~10 s per loop, play/pause; reduced motion starts paused and shows the end the button names). A clicked point shows the value at the current hour. `snow-height` has no forecast. `new-snow` keeps its period and until selects. `new-snow` (cm; 6–72 h periods, R = cm), `temp` (°C, hourly, forecast ~53 h, °C = (R − 120) / 2), `wind` (km/h, hourly, R = km/h), `gust` (km/h, hourly, R = km/h), `snow-height` (cm, hourly, analysis only, R = cm). All but `gust` are on the Austria Lambert grid (EPSG:31287, reprojected in the browser, 500 m GIF / 1 km PNG); `gust` is a plain lat/lon box `[lon0, lat0, lon1, lat1]` and its GIF is opaque, so the border colour is cleared by flood fill from the edges. Licence not stated; the page credits GeoSphere Austria / avalanche.report |
| Map place and peak coordinates (`PLACES`, `PEAKS` in `app.js`) | OpenStreetMap via Nominatim, checked 2026-11. St. Christoph uses its village node; Valluga is the OSM peak node; St. Anton, Pettneu and Ischgl keep their hand-entered values, because Nominatim only has municipality centroids for them (80–470 m away) |
| Forecast | Open-Meteo (free tier), 10 days hourly |

## Run locally

```bash
python3 -m unittest discover tests
uv run --project weather python fetch.py   # needs R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY
```

## Checks (CI)

`.github/workflows/ci.yml` runs on every pull request and on pushes to `main`: `python` (ruff check, ruff format --check, `python3 -m unittest discover tests`), `js` (ESLint with the repo rules in `eslint-rules/`, Prettier check on `app.js`/`lib.js`/`overlay.js`, `node --test`), `html` (html-validate, pinned + SRI check, README field check), `workflows` (actionlint) and `smoke` (Playwright against `tests/fixtures/data`, 390 and 430 px, light and dark; screenshots are uploaded as an artifact).

Locally:

```bash
npm ci
npm run lint && npm test        # JS, HTML and repo checks
npm run format                  # Prettier on app.js, lib.js, overlay.js
npx playwright test --trace off # smoke test; screenshots in test-results/
pip install -r requirements-dev.txt && ruff check . && ruff format --check .
```

Custom rules: no `spanGaps: true` (ESLint), `localStorage`/`sessionStorage` only inside `try` (`eslint-rules/storage-in-try.js`), every external script/stylesheet pinned and with `integrity` (`scripts/check-sri.mjs`), every data field in this README (`scripts/check-readme-fields.mjs`).

### Require CI before merge (repo owner, one-time)

The files in `.github/rulesets/` are only copies; a ruleset takes effect once applied: Settings → Rules → Rulesets → New ruleset → Import a ruleset, pick the file, check that Enforcement is Active.
`protect-branches.json` (all branches: no force-push, creation or deletion) stays as it is. `require-ci.json` adds, for `main` only, a required pull request and the `python`, `js`, `html`, `workflows` and `smoke` checks (names = the job ids in `ci.yml`); repository admins can still bypass.
