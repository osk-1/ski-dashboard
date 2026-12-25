"""The hourly picture becomes depths that people read off the map."""

import json
import struct
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from correct import HEIGHTS, HOURLY, cell_middles, km
from run import Feed
from sources import avalanche
from store import Folder
from tests.test_run import Web

NOW = datetime(2026, 12, 26, 6, 0, tzinfo=UTC)
BOX = [20500, 190500, 719500, 619500]
PLACE = (10.211916, 47.147023)


def png(rows: list[list[int]], kind: int = 0) -> bytes:
    """Write grey values as RGB, with one filter for every row."""
    raw, above = b"", [0] * len(rows[0])
    for row in rows:
        left = corner = 0
        line = []
        for value, up in zip(row, above, strict=True):
            paeth = avalanche._paeth(left, up, corner)  # noqa: SLF001
            predicted = (0, left, up, (left + up) // 2, paeth)[kind]
            line += [(value - predicted) % 256] * 3
            left, corner = value, up
        above = row
        raw += bytes([kind, *line])

    def chunk(name: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + name + body + b"0000"

    head = struct.pack(">IIBBBBB", len(rows[0]), len(rows), 8, 2, 0, 0, 0)
    body = chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw))
    return avalanche.SIGNATURE + body + chunk(b"IEND", b"")


def config(at: str) -> bytes:
    """Name the newest hour."""
    return json.dumps(
        {
            "timeRanges": [{"maxAnalysisTimestamp": at}],
            "boundingBoxes": [{"bbox": []}, {"lambert": BOX}],
        }
    ).encode()


@pytest.mark.parametrize("kind", range(5))
def test_every_png_filter_is_undone(kind: int) -> None:
    """A wrong one would invent depths."""
    rows = [[0, 250, 3, 90], [12, 7, 200, 1], [255, 0, 0, 128]]
    assert [list(row) for row in avalanche.red(png(rows, kind))] == rows


def picture(x: float, y: float, value: int, rest: int = 100) -> bytes:
    """Draw one pixel on an even ground."""
    rows = [[rest] * 699 for _ in range(429)]
    rows[int((BOX[3] - y) / 1000)][int((x - BOX[0]) / 1000)] = value
    return png(rows)


def test_a_place_reads_its_own_pixel() -> None:
    """Ulmerhütte must show the pixel that covers it."""
    x, y = avalanche.lambert(PLACE[1], PLACE[0])
    assert (round(x), round(y)) == (163418, 365527)
    cells = json.loads(HOURLY.read_text())
    cm = avalanche.depths(picture(x, y, 150), BOX, cells)
    shown = {"corners": cells["corners"], "width": cells["width"], "cm": cm}
    middles = cell_middles(shown)
    assert cm[min(range(len(cm)), key=lambda i: km(middles[i], PLACE))] == 150
    assert sorted(cm)[-2:] == [100, 150]
    with pytest.raises(ValueError, match="another grid"):
        avalanche.depths(picture(x, y, 150), [0, *BOX[1:]], cells)


def test_an_old_picture_is_not_used() -> None:
    """Yesterday's snow must not pass for this morning's."""
    address, box = avalanche.latest(config("2026-12-26T05:00:00+00:00"), NOW)
    assert address.endswith("2026/2026-12-26/2026-12-26_05-00_snow-height.png")
    assert box == BOX
    with pytest.raises(ValueError, match="newest"):
        avalanche.latest(config("2026-12-25T23:00:00+00:00"), NOW)


def test_the_daily_model_stands_in_and_the_day_is_built_once(tmp_path: Path) -> None:
    """A failed morning is made good later, a good one is left alone."""
    heights = json.loads(HEIGHTS.read_text())
    daily = {"day": "2026-12-24", "corners": heights["corners"], "width": 33}
    daily["cm"] = [90] * len(heights["metres"])
    x, y = avalanche.lambert(PLACE[1], PLACE[0])
    replies = {"v1/grid": b""}
    store = Folder(tmp_path)

    def run(hours: int) -> dict:
        feed = Feed(store, Web(**replies), NOW + timedelta(hours=hours))
        with patch("run.snowgrid.parse", return_value=daily):
            feed.snow()
        return store.read("snow.json")

    assert run(0)["day"] == "2026-12-24"
    replies |= {
        "snow-height/config.json": config("2026-12-26T09:00:00+00:00"),
        "snow-height/2026": picture(x, y, 250),
    }
    found = run(5)
    assert (found["day"], max(found["cm"])) == ("2026-12-26", 250)
    replies.clear()
    assert run(11) == found


def test_an_empty_picture_is_not_taken_for_bare_ground() -> None:
    """The daily model stays."""
    replies = {
        "snow-height/config.json": config("2026-12-26T05:00:00+00:00"),
        "snow-height/2026": png([[0] * 699] * 429),
    }
    feed = Feed(Folder(Path()), Web(**replies), NOW)
    with pytest.raises(ValueError, match="far less"):
        feed.hourly({"cm": [90]})
