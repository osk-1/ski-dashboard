"""Avalanche bulletins of both states, in the CAAML 6 format."""

import json
from datetime import datetime
from pathlib import Path

from model import utc

# why: from gitlab.com/eaws/eaws-regions (CC0), cut to the map, 2026-12-23.
SHAPES = Path(__file__).parents[1] / "regions.geojson"
# why: any other word is an error, because a guess could hide a danger.
LEVELS = {
    "no_rating": None,
    "no_snow": 0,
    "low": 1,
    "moderate": 2,
    "considerable": 3,
    "high": 4,
    "very_high": 5,
}
TIROL = "https://static.avalanche.report/bulletins/latest/EUREGIO_en_CAAMLv6.json"
# shortcut: missing until the first bulletin of a season, which counts as a failure.
# Handle it if the emails before December annoy.
VORARLBERG = "https://static.lawinen-warnung.eu/bulletins/latest/AT-08_en_CAAMLv6.json"


def _elevation(part: dict) -> dict:
    """Give the lower and upper limit in metres, or as the word treeline."""
    limits = part.get("elevation") or {}
    return {
        name: int(limit) if limit.isdecimal() else limit
        for name, limit in (
            ("above", limits.get("lowerBound")),
            ("below", limits.get("upperBound")),
        )
        if limit is not None
    }


def _bulletin(bulletin: dict) -> dict:
    valid = bulletin["validTime"]
    return {
        "published": utc(datetime.fromisoformat(bulletin["publicationTime"])),
        "validFrom": utc(datetime.fromisoformat(valid["startTime"])),
        "validUntil": utc(datetime.fromisoformat(valid["endTime"])),
        "ratings": [
            {
                "level": LEVELS[rating["mainValue"]],
                "period": rating.get("validTimePeriod", "all_day"),
                **_elevation(rating),
            }
            # why: an empty list must not look like a bulletin without danger.
            for rating in bulletin["dangerRatings"] or [{"mainValue": "no_rating"}]
        ],
        "problems": [
            {
                "type": problem["problemType"],
                "period": problem.get("validTimePeriod", "all_day"),
                "aspects": problem.get("aspects", []),
                **_elevation(problem),
            }
            for problem in bulletin.get("avalancheProblems", [])
        ],
    }


def parse(raw: bytes) -> list[dict]:
    """Read the regions of the map from one bulletin."""
    shapes = {
        feature["properties"]["id"]: feature["geometry"]
        for feature in json.loads(SHAPES.read_text())["features"]
    }
    regions = [
        {
            "id": region["regionID"],
            "name": region["name"],
            "geometry": shapes[region["regionID"]],
            **_bulletin(bulletin),
        }
        for bulletin in json.loads(raw)["bulletins"]
        for region in bulletin["regions"]
        if region["regionID"] in shapes
    ]
    if not regions:
        msg = "the bulletin names no region of the map"
        raise ValueError(msg)
    return regions
