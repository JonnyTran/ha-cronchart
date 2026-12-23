import json
import subprocess
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.cronchart.chart import (
    build_card,
    fill,
    keep_seconds,
    select,
    since,
    to_points,
    variables,
)

D = 86400
NOW = datetime(2026, 12, 22, 14, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("card", "days"),
    [
        ({"graph_span": "30d"}, 30),
        ({}, 1),
        ({"graph_span": "1d12h"}, 1.5),
        ({"span": {"start": "month"}, "graph_span": "1d"}, 31),
        (
            {
                "graph_span": "7d",
                "span": {"end": "day", "offset": "-1d"},
                "series": [{"offset": "-7d"}, {"group_by": {"duration": "1h"}}],
            },
            7 + 1 + 7 + 1 / 24,
        ),
        ({"graph_span": "7d", "all_series_config": {"group_by": {"duration": "2d"}}, "series": [{}]}, 9),
    ],
)
def test_keep_seconds(card, days):
    assert keep_seconds({"card": card}) / D == days


@pytest.mark.parametrize(("keep", "expected"), [("500ms", 0.5), ("5minutes", 300), ("30seconds", 30)])
def test_keep_units(keep, expected):
    assert keep_seconds({"card": {}, "keep": keep}) == expected


def test_bad_align():
    with pytest.raises(ValueError, match="align"):
        since({"align": "week"}, None, NOW, D)


def test_keep_overrides():
    assert keep_seconds({"card": {"range_selector": {}}, "keep": "90d"}) == 90 * D


@pytest.mark.parametrize(
    "card",
    [{"range_selector": {}}, {"graph_span": "[[[ x ]]]"}, {"graph_span": "7 bananas"}, {"series": [{"compare": True}]}],
)
def test_keep_rejected(card):
    with pytest.raises(ValueError):
        keep_seconds({"card": card})


@pytest.mark.parametrize(
    ("cfg", "saved", "expected"),
    [
        ({}, None, "2026-11-22T14:30:00Z"),
        ({"align": "day", "lag": "1h"}, "2026-12-22T00:30:00Z", "2026-12-21T00:00:00Z"),
        ({"format": "ms"}, 1797949800000, 1797949800000),
        ({"format": "date"}, "2026-12-20", "2026-12-20"),
        ({"format": "raw", "initial_value": 0}, None, 0),
        ({}, "2020-01-01T00:00:00Z", "2026-11-22T14:30:00Z"),
    ],
)
def test_since(cfg, saved, expected):
    assert since(cfg, saved, NOW, 30 * D) == expected


def test_fill():
    value = {"a": "{{ cursor }}", "b": ["x-{{cursor}}", {"c": "{{ other }}"}], "d": 5}
    assert fill(value, {"cursor": 17}) == {"a": 17, "b": ["x-17", {"c": "{{ other }}"}], "d": 5}


def points(records, mapping, tz=UTC):
    return list(to_points(records, mapping, tz))


def test_points_after_jq():
    raw = [
        {"date": "2026-12-20", "model": "a", "tokens": 10},
        {"date": "2026-12-20", "model": "a", "tokens": 5},
        {"date": "2026-12-20", "model": "b.1", "tokens": 7},
    ]
    prog = "group_by([.date, .model]) | map(.[0] + {tokens: (map(.tokens) | add)})"
    done = subprocess.run(["jq", "-c", prog], input=json.dumps(raw), capture_output=True, text=True, check=True)
    assert points(json.loads(done.stdout), {"x": "date", "y": "tokens", "split_by": "model"}) == [
        ("a", 1797724800000, "[15]"),
        ("b.1", 1797724800000, "[7]"),
    ]


def test_points_date_without_zone():
    zone = ZoneInfo("America/Los_Angeles")
    ts = points([{"d": "2026-12-20", "v": 1}], {"x": "d", "y": "v"}, zone)[0][1]
    assert datetime.fromtimestamp(ts / 1000, zone).isoformat() == "2026-12-20T00:00:00-08:00"


def test_points_columns_and_label():
    row = [{"t": 1797724800, "in": 1, "out": 2, "o": 1, "h": 5, "l": 0, "c": 4, "n": "Peak", "m": "a"}]
    assert points(row, {"x": "t", "y": ["in", "out"], "split_by": "m"}) == [
        ("a in", 1797724800000, "[1]"),
        ("a out", 1797724800000, "[2]"),
    ]
    assert points(row, {"x": "t", "y": {"price": ["o", "h", "l", "c"]}, "label": "n"}) == [
        ("price", 1797724800000, '[[1, 5, 0, 4], {"label": "Peak"}]')
    ]


def test_build_card():
    chart = {"map": {}, "card": {"graph_span": "7d", "variables": {"a": 1}}}
    card = build_card("u", chart, "sensor.u", ["a", "b.1"], {"a": 0, "cur": "USD"})
    assert [s["name"] for s in card["series"]] == ["a", "b.1"]
    assert card["variables"] == {"a": 1, "cur": "USD"}
    assert '"series": "b.1"' in card["series"][1]["data_generator"]
    real = {"card": {"series": [{"entity": "sensor.real"}]}}
    assert build_card("u", real, "e", [], {})["series"] == [{"entity": "sensor.real"}]


def test_snapshot_card():
    card = build_card("u", {"card": {}}, "e", ["old rows"], {"records": [{"x": 1}]})
    assert card["series"] == [
        {"name": "u", "entity": "e", "data_generator": "const rows = variables.records; return rows;"}
    ]


def test_code_in_a_response_does_not_run():
    chart = {"card": {"variables": {"mine": "[[[ return 1 ]]]"}}}
    card = build_card("u", chart, "e", [], {"title": " [[[ alert(1) ]]]", "n": 1, "records": [{"a": "[[[ x ]]]"}]})
    assert card["variables"] == {"title": " [[\u200b[ alert(1) ]]]", "n": 1, "records": [{"a": "[[\u200b[ x ]]]"}], "mine": "[[[ return 1 ]]]"}


def test_category_axis_is_for_snapshots():
    chart = {"card": {"apex_config": {"xaxis": {"type": "category"}, "chart": {"type": "bar", "events": {"click": "c"}}}}}
    card = build_card("u", chart, "e", [], {})
    look = card["apex_config"]["chart"]
    assert look["type"] == "bar" and set(look["events"]) == {"click", "beforeMount"}
    assert "category: x" in card["series"][0]["data_generator"]
    assert "events" not in str(build_card("u", {"map": {}, "card": {"apex_config": {"xaxis": {"type": "category"}}}}, "e", ["a"], {}))
    assert set(chart["card"]["apex_config"]["chart"]["events"]) == {"click"}


def test_snapshot_before_its_first_fetch():
    assert build_card("u", {"card": {}}, "e", [], {})["variables"] == {"records": []}
    assert build_card("u", {"map": {}, "card": {}}, "e", [], {})["variables"] == {}


@pytest.mark.parametrize(
    "card",
    [{"series": [{"name": "a", "transform": "return x;"}]}, {"all_series_config": {"transform": "return x;"}}],
)
def test_transform_rejected(card):
    with pytest.raises(ValueError, match="transform"):
        build_card("u", {"card": card}, "e", ["a"], {})


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({"breakpoint": "480", "options": {}}, "breakpoint"),
        ({"breakpoint": 480, "options": {"series": []}}, "series"),
        ({"breakpoint": 480, "options": {"variables": {}}}, "variables"),
    ],
)
def test_responsive_rejected(entry, message):
    with pytest.raises(ValueError, match=message):
        build_card("u", {"card": {"responsive": [entry]}}, "e", [], {})


def test_all_series_config():
    card = {"all_series_config": {"data_generator": "return rows.slice(1);"}}
    assert build_card("u", {"map": {}, "card": card}, "e", ["a"], {})["series"][0]["data_generator"].endswith("return rows.slice(1);")
    card = {"all_series_config": {"entity": "sensor.real"}, "series": [{"name": "a"}]}
    assert build_card("u", {"card": card}, "e", [], {})["series"] == [{"name": "a"}]


DATA = {
    "meta": {"currency": "USD", "none": None},
    "data": [{"n": 1, "d": [1]}, {"n": 2, "d": [1, 2]}, {"n": 3, "d": []}],
}


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("$.data[*].n", [1, 2, 3]),
        ("$..n", [1, 2, 3]),
        ("$.data[-1].n", [3]),
        ("$.data[0,1].n", [1, 2]),
        ("$.data[?@.n > 1].n", [2, 3]),
        ("$.data[?length(@.d) >= 2].n", [2]),
        ("$.missing[*]", []),
    ],
)
def test_select(path, expected):
    assert select(path, DATA) == expected


def test_variables_scalar_or_list():
    paths = {
        "currency": "$.meta.currency",
        "last": "$.data[-1]['n']",
        "null": "$.meta.none",
        "missing": "$.meta.nope",
        "all": "$.data[*].n",
        "one_match": "$.data[?@.n == 1].n",
        "no_match": "$.nope[*]",
    }
    assert variables(paths, DATA) == {
        "currency": "USD",
        "last": 3,
        "null": None,
        "missing": None,
        "all": [1, 2, 3],
        "one_match": [1],
        "no_match": [],
    }


@pytest.mark.parametrize("path", ["data[*]", "$.data[", "$.data.length()", ""])
def test_bad_path(path):
    for call in (lambda: select(path, DATA), lambda: variables({"v": path}, DATA)):
        with pytest.raises(ValueError, match="bad JSONPath"):
            call()
