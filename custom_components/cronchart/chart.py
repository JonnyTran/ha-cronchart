import json
import re
from datetime import UTC, datetime, timedelta

import jsonpath_rfc9535 as jsonpath

UNITS = {"ms": 0.001, "s": 1, "sec": 1, "second": 1, "min": 60, "minute": 60, "m": 60, "h": 3600, "hour": 3600, "d": 86400, "day": 86400, "w": 604800,
         "week": 604800, "isoweek": 604800, "month": 31 * 86400, "y": 366 * 86400, "year": 366 * 86400}
UNBOUNDED = ("range_selector", "energy_date_selection", "sync")

def seconds(text):
    parts = re.findall(r"([\d.]+)\s*([a-z]+)", str(text).lower())
    if not parts or re.sub(r"[\d.]+\s*[a-z]+|[\s+-]", "", str(text).lower()):
        raise ValueError(f"cannot read duration {text!r}")
    total = sum(float(n) * (UNITS.get(u) or UNITS.get(u.rstrip("s")) or bad(text)) for n, u in parts)
    return -total if str(text).strip().startswith("-") else total

def bad(text):
    raise ValueError(f"cannot read duration {text!r}")

def keep_seconds(chart):
    if "keep" in chart:
        return seconds(chart["keep"])
    card = chart["card"]
    every = card.get("all_series_config", {})
    series = [{**every, **s} for s in card.get("series", [{}])]
    span = card.get("span", {})
    ranges = [card.get("graph_span", "24h"), *span.values(), *(s.get("offset", "") for s in series)]
    if any(k in card for k in UNBOUNDED) or any("[[[" in str(r) for r in ranges) or any("compare" in s for s in series):
        raise ValueError("this card has no fixed range: set 'keep', e.g. keep: 90d")
    base = seconds("1" + span["start"]) if "start" in span else seconds(card.get("graph_span", "24h"))
    back = min(0, seconds(span["offset"])) if "offset" in span else 0
    offset = min([0, *(seconds(s["offset"]) for s in series if "offset" in s)])
    bucket = max([0, *(seconds(s["group_by"]["duration"]) for s in series if "duration" in s.get("group_by", {}))])
    return base - back - offset + bucket

REFETCH = ("connection", "requests", "method", "resource", "params", "payload", "headers", "cursor", "select", "jq", "map")

def needs_reset(old, new):
    """Whether an edit means stored rows must be fetched again."""
    # a snapshot is only variables, so a new one must not wait for the next cron time
    keys = REFETCH if "map" in new else (*REFETCH, "variables")
    if any(old.get(k) != new.get(k) for k in keys):
        return True
    try:
        return keep_seconds(new) > keep_seconds(old)
    except (ValueError, TypeError, KeyError, AttributeError):
        return True

def to_dt(value, tz=UTC):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)

def cursor_dt(value, how):
    return to_dt(float(value) if how in ("s", "ms") and isinstance(value, str) else value)

def fmt(dt, how):
    return {"iso": lambda: dt.isoformat().replace("+00:00", "Z"), "date": lambda: dt.date().isoformat(),
            "s": lambda: int(dt.timestamp()), "ms": lambda: int(dt.timestamp() * 1000)}[how]()

def since(cfg, saved, now, keep):
    how = cfg.get("format", "iso")
    if how == "raw":
        return cfg["initial_value"] if saved is None else saved
    oldest = now - timedelta(seconds=keep)
    dt = max(cursor_dt(saved, how) - timedelta(seconds=seconds(cfg.get("lag", "0s"))), oldest) if saved is not None else oldest
    if align := cfg.get("align"):
        if align not in ("hour", "day"):
            raise ValueError(f"'align' must be hour or day, not {align!r}")
        dt = dt.replace(minute=0, second=0, microsecond=0, **({"hour": 0} if align == "day" else {}))
    return fmt(dt, how)

def fill(value, tokens):
    if isinstance(value, dict):
        return {k: fill(v, tokens) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, tokens) for v in value]
    if isinstance(value, str):
        if (m := re.fullmatch(r"\{\{\s*(\w+)\s*\}\}", value)) and m[1] in tokens:
            return tokens[m[1]]
        return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(tokens.get(m[1], m[0])), value)
    return value

def to_points(records, m, tz):
    y = m["y"]
    columns = y if isinstance(y, dict) else {k: k for k in ([y] if isinstance(y, str) else y)}
    for r in records:
        ts = int(to_dt(r[m["x"]], tz).timestamp() * 1000)
        for name, key in columns.items():
            if split := m.get("split_by"):
                name = str(r[split]) if len(columns) == 1 else f"{r[split]} {name}"
            point = [[r[k] for k in key] if isinstance(key, list) else r[key]]
            if label := m.get("label"):
                point.append({"label": r[label]})
            yield name, ts, json.dumps(point)

def _inert(value):
    # apexcharts-card runs a text variable that is [[[ code ]]], and an API's text must not run
    if isinstance(value, dict):
        return {k: _inert(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_inert(v) for v in value]
    return value.replace("[[[", "[[\u200b[") if isinstance(value, str) else value

# apexcharts-card reads every x as a date and gives the axis its time range, so in a
# category chart the text travels beside x and is put back when the points are drawn
CATEGORY_POINTS = """return (await (async () => { %s
})()).map((p, i) => {
  const { x, ...point } = Array.isArray(p) ? { x: p[0], y: p[1] } : p;
  return { ...point, x: i + 1, category: x };
});"""
CATEGORY_AXIS = """[[[ return (chart) => {
  const update = chart.updateOptions.bind(chart);
  // a series type, which the card always sets, would draw these as lines
  const whole = ["heatmap", "treemap", "radar"].includes(chart.w.config.chart.type);
  const drawn = ({ type, ...s }) => ({
    ...s, ...(!whole && type && { type }), data: s.data.map(({ category, ...p }) => ({ ...p, x: category })),
  });
  if (whole) chart.w.config.series.forEach((s) => delete s.type);
  chart.updateOptions = ({ xaxis, series, ...options }, ...rest) =>
    update({ ...options, ...(series && { series: series.map(drawn) }) }, ...rest);
} ]]]"""

def build_card(chart_id, chart, entity, names, variables):
    card = {"type": "custom:apexcharts-card", **chart["card"]}
    snapshot = "map" not in chart
    # empty until the first fetch, so that templates can already read it
    empty = {"records": []} if snapshot else {}
    card["variables"] = {**empty, **_inert(variables), **card.get("variables", {})}
    every = card.get("all_series_config", {})
    apex = card.get("apex_config", {})
    category = snapshot and apex.get("xaxis", {}).get("type") == "category"
    if category:
        look = apex.get("chart", {})
        events = {**look.get("events", {}), "beforeMount": CATEGORY_AXIS}
        card["apex_config"] = {**apex, "chart": {**look, "events": events}}
    series = []
    for s in card.get("series") or [{"name": n} for n in ([chart_id] if snapshot else names)]:
        merged = {**every, **s}
        if "entity" not in merged:
            if "transform" in merged:
                raise ValueError("'transform' is ignored for cronchart data: use data_generator with 'rows'")
            msg = json.dumps({"type": "cronchart/rows", "chart": chart_id, "series": s.get("id", s.get("name"))})
            rows = "variables.records" if snapshot else f"await hass.callWS({{...{msg}, start: +start, end: +end}})"
            code = f"const rows = {rows}; {merged.get('data_generator', 'return rows;')}"
            # extend_to would add a point at the current time
            s = {**s, "entity": entity, "data_generator": CATEGORY_POINTS % code if category else code,
                 **({"extend_to": False} if category else {})}
        series.append(s)
    card["series"] = series
    for r in card.get("responsive", []):
        if isinstance(r["breakpoint"], bool) or not isinstance(r["breakpoint"], (int, float)):
            raise ValueError("card.responsive: 'breakpoint' must be a width in pixels")
        if {"series", "type", "variables", "responsive"} & r["options"].keys():
            raise ValueError("card.responsive: series, variables and type cannot change with the width; use all_series_config")
    return card

def _jsonpath(path, data):
    try:
        return jsonpath.compile(path).findall(data)
    except jsonpath.JSONPathError as err:
        # str(err) raises IndexError for an empty path in 2.2.0.
        raise ValueError(f"bad JSONPath {path!r}: {err.args[0]}") from err

def _singular(path):
    # RFC 9535 only lets a singular query be compared; the library has no public check for one.
    try:
        jsonpath.compile(f"$[?{path} == 0]")
    except jsonpath.JSONPathTypeError:
        return False
    return True

def select(path, data):
    return _jsonpath(path, data)

def variables(paths, data):
    out = {}
    for name, path in paths.items():
        found = _jsonpath(path, data)
        out[name] = (found[0] if found else None) if _singular(path) else found
    return out
