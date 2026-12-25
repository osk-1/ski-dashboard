"""The hourly snow depth that avalanche.report draws from GeoSphere's model."""

import json
import math
import zlib
from datetime import datetime, timedelta
from itertools import batched
from struct import unpack

ATTRIBUTION = (
    "Snow depth: GeoSphere Austria model via avalanche.report, used with permission"
)
FILES = "https://static.avalanche.report/zamg_meteo/overlays/snow-height/"
CONFIG = f"{FILES}config.json"
OLD = timedelta(hours=6)
# why: the picture cannot hold more, so a cell at this value may be deeper.
CAP = 250
LARGEST = 2000
SIGNATURE = b"\x89PNG\r\n\x1a\n"


def lambert(lat: float, lon: float) -> tuple[float, float]:
    """Give the metres of a place on the Austria Lambert grid (EPSG:31287)."""
    a, f = 6377397.155, 1 / 299.1528128
    e = math.sqrt(2 * f - f * f)

    def m(p: float) -> float:
        return math.cos(p) / math.sqrt(1 - (e * math.sin(p)) ** 2)

    def t(p: float) -> float:
        root = ((1 - e * math.sin(p)) / (1 + e * math.sin(p))) ** (e / 2)
        return math.tan(math.pi / 4 - p / 2) / root

    south, north, middle = (math.radians(d) for d in (46, 49, 47.5))
    n = math.log(m(north) / m(south)) / math.log(t(north) / t(south))
    scale = a * m(north) / (n * t(north) ** n)
    q = scale * t(math.radians(lat)) ** n
    g = n * math.radians(lon - 13 - 1 / 3)
    return 400000 + q * math.sin(g), 400000 + scale * t(middle) ** n - q * math.cos(g)


def latest(config: bytes, now: datetime) -> tuple[str, list[float]]:
    """Give the address of the newest picture and the box that it covers."""
    reply = json.loads(config)
    (hours,) = reply["timeRanges"]
    at = datetime.fromisoformat(hours["maxAnalysisTimestamp"])
    if not timedelta() <= now - at <= OLD:
        msg = f"the newest snow depth is from {at}"
        raise ValueError(msg)
    (box,) = (b["lambert"] for b in reply["boundingBoxes"] if "lambert" in b)
    return f"{FILES}{at:%Y/%Y-%m-%d/%Y-%m-%d_%H}-00_snow-height.png", box


def _paeth(left: int, up: int, corner: int) -> int:
    guess = left + up - corner
    return min((left, up, corner), key=lambda value: abs(guess - value))


def red(png: bytes) -> list[bytes]:
    """Read the red channel of an 8-bit RGB picture, row by row."""
    if not png.startswith(SIGNATURE):
        msg = "not a PNG"
        raise ValueError(msg)
    at, data = len(SIGNATURE), b""
    width = height = 0
    while at < len(png):
        size, kind = unpack(">I4s", png[at : at + 8])
        body = png[at + 8 : at + 8 + size]
        at += size + 12
        if kind == b"IHDR":
            width, height, *form = unpack(">IIBBBBB", body)
            if form != [8, 2, 0, 0, 0] or max(width, height) > LARGEST:
                msg = "the PNG has another form"
                raise ValueError(msg)
        elif kind == b"IDAT":
            data += body
    line = 3 * width + 1
    raw = zlib.decompressobj().decompress(data, line * height)
    if not width or len(raw) != line * height:
        msg = "the PNG is cut off"
        raise ValueError(msg)
    above, rows = bytes(width), []
    for filtered in batched(raw, line, strict=True):
        kind, row = filtered[0], bytearray(filtered[1::3])
        left = corner = 0
        for i, up in enumerate(above):
            predicted = (0, left, up, (left + up) // 2, _paeth(left, up, corner))[kind]
            row[i] = left = (row[i] + predicted) % 256
            corner = up
        above = bytes(row)
        rows.append(above)
    return rows


def depths(png: bytes, box: list[float], cells: dict) -> list[int]:
    """Cut the map's cells out of the picture, rows from north to south."""
    west, south, east, north = box
    rows = red(png)
    size = (round((east - west) / 1000), round((north - south) / 1000))
    if box != cells["box"] or size != (len(rows[0]), len(rows)):
        msg = "the picture has another grid"
        raise ValueError(msg)
    first, width = cells["column"], cells["width"]
    height = len(cells["metres"]) // width
    return [
        cm
        for row in rows[cells["row"] : cells["row"] + height]
        for cm in row[first : first + width]
    ]
