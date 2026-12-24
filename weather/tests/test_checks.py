"""A doubtful value that is not marked would be trusted."""

import pytest

from checks import flags

HOURS = [f"2026-12-22T{hour:02}:10Z" for hour in range(24)]


def last_flag(field: str, **values: list[float]) -> str | None:
    """Give the flag of the newest value of a field, from hourly values."""
    series = {
        name: list(zip(HOURS, numbers, strict=False))
        for name, numbers in values.items()
    }
    return flags(series)[field][-1]


@pytest.mark.parametrize(
    ("field", "values", "expected"),
    [
        ("snowHeight", {"snowHeight": [801]}, "out of range"),
        ("snowHeight", {"snowHeight": [50, 81]}, "jump"),
        ("snowHeight", {"snowHeight": [50, 80]}, None),
        ("snowHeight", {"snowHeight": [50, 34]}, "jump"),
        ("temperature", {"temperature": [-4] * 6}, "stuck"),
        ("temperature", {"temperature": [-4] * 5}, None),
        ("windDirection", {"windDirection": [200] * 6, "wind": [6] * 6}, "stuck"),
        ("windDirection", {"windDirection": [200] * 6, "wind": [5] * 6}, None),
        ("gust", {"wind": [20], "gust": [19]}, "gust below wind"),
        (
            "wind",
            {"wind": [0] * 3, "temperature": [-1, -2, -3], "humidity": [96] * 3},
            "frozen",
        ),
        (
            "wind",
            {"wind": [0] * 3, "temperature": [-1, -2, -3], "humidity": [80] * 3},
            None,
        ),
    ],
)
def test_marks_doubtful_values(
    field: str, values: dict[str, list[float]], expected: str | None
) -> None:
    """Each limit, just inside and just outside."""
    assert last_flag(field, **values) == expected


def test_a_change_across_a_gap_is_no_jump() -> None:
    """A night without data can bring half a metre of snow."""
    points = [(HOURS[0], 50.0), (HOURS[9], 100.0)]
    assert flags({"snowHeight": points}) == {"snowHeight": [None, None]}
