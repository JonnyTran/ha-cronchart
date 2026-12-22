"""Chart any HTTP API, polled on a cron schedule."""

import json
from datetime import timedelta
from typing import Any

import probatio
import yaml
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from . import chart, fetch
from .const import DOMAIN

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SHOWN = 5
SHOWN_SERIES = 20
SHOWN_CHARS = 2000


def _scalar(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise probatio.Invalid("expected text or a number")
    return value


def _timeout(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return value
    raise probatio.Invalid("expected seconds above 0")


CHART_SCHEMA = probatio.Schema(
    {
        probatio.Required("name"): str,
        probatio.Required("connection"): str,
        probatio.Required("resource"): str,
        probatio.Optional("method", default="GET"): probatio.In(["GET", "POST"]),
        probatio.Optional("params", default=dict): {
            str: probatio.Any(_scalar, [_scalar])
        },
        probatio.Optional("payload"): probatio.Any(dict, str),
        probatio.Optional("headers", default=dict): {str: _scalar},
        probatio.Optional("timeout", default=10): _timeout,
        probatio.Required("cron"): str,
        probatio.Optional("cursor"): {
            probatio.Required("select"): str,
            probatio.Optional("format"): probatio.In(["iso", "date", "s", "ms", "raw"]),
            probatio.Optional("lag"): str,
            probatio.Optional("align"): probatio.In(["hour", "day"]),
            probatio.Optional("initial_value"): _scalar,
        },
        probatio.Required("select"): str,
        probatio.Optional("jq"): str,
        probatio.Required("map"): {
            probatio.Required("x"): str,
            probatio.Required("y"): probatio.Any(
                str, [str], {str: probatio.Any(str, [str])}
            ),
            probatio.Optional("split_by"): str,
            probatio.Optional("label"): str,
        },
        probatio.Optional("variables", default=dict): {str: str},
        probatio.Required("card"): dict,
        probatio.Optional("keep"): str,
    }
)


class _Loader(yaml.SafeLoader):
    """Safe YAML that keeps dates as text."""


_Loader.yaml_implicit_resolvers = {
    first: [r for r in resolvers if r[0] != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _parse(text: str) -> dict[str, Any]:
    try:
        document = yaml.load(text, Loader=_Loader)
    except yaml.MarkedYAMLError as err:
        line = f" at line {err.problem_mark.line + 1}" if err.problem_mark else ""
        raise ValueError(f"bad YAML{line}: {err.problem}") from None
    except (yaml.YAMLError, ValueError) as err:
        raise ValueError(f"bad YAML: {type(err).__name__}") from None
    try:
        doc = CHART_SCHEMA(document)
    except probatio.Invalid as err:
        raise ValueError(f"invalid chart: {err}") from None
    if slugify(doc["name"]) in ("", "unknown"):
        raise ValueError("invalid chart: 'name' needs letters or digits")
    if doc["method"] == "GET" and "payload" in doc:
        raise ValueError("invalid chart: 'payload' needs method: POST")
    cursor = doc.get("cursor", {})
    if cursor.get("format") == "raw" and "initial_value" not in cursor:
        raise ValueError("invalid chart: cursor format raw needs 'initial_value'")
    if any(k.lower() == "host" for k in doc["headers"]):
        raise ValueError("invalid chart: the Host header cannot be set")
    return doc


def _newest(cursor: dict, data: Any) -> Any:
    found = chart.select(cursor["select"], data)
    how = cursor.get("format", "iso")
    if not found or how == "raw":
        return found[-1] if found else None

    def when(value):
        numeric = how in ("s", "ms") and isinstance(value, str)
        return chart.to_dt(float(value) if numeric else value)

    try:
        return max(found, key=when)
    except (ValueError, TypeError, OverflowError, OSError):
        raise ValueError("cursor.select: a value is not a date") from None


def _points(records: list, mapping: dict, oldest: int, tz) -> tuple[dict, int]:
    """Return {series: {ts: point}} and how many points were older than 'keep'."""
    series: dict[str, dict[int, str]] = {}
    dropped = 0
    for number, record in enumerate(records, 1):
        if not isinstance(record, dict):
            raise ValueError(
                f"record {number} is not an object: 'select' must match the "
                "records themselves, e.g. $.data[*]"
            )
        try:
            points = list(chart.to_points([record], mapping, tz))
        except KeyError as err:
            raise ValueError(f"record {number} has no key {err.args[0]!r}") from None
        except (ValueError, TypeError, OverflowError, OSError):
            raise ValueError(
                f"record {number}: {mapping['x']!r} is not a date"
            ) from None
        for name, ts, point in points:
            if ts < oldest:
                dropped += 1
            else:
                series.setdefault(name, {})[ts] = point
    return series, dropped


def _short(value: Any) -> Any:
    """Cut a large value; only ever call this on scrubbed data."""
    text = json.dumps(value)
    return value if len(text) <= SHOWN_CHARS else f"{text[:SHOWN_CHARS]}..."


async def _preview(hass: HomeAssistant, text: str, scrub) -> dict[str, Any]:
    doc = _parse(text)
    entry = hass.config_entries.async_entry_for_domain_unique_id(
        DOMAIN, doc["connection"]
    )
    if entry is None:
        raise ValueError(f"unknown connection {doc['connection']!r}")
    if entry.state is not ConfigEntryState.LOADED:
        raise ValueError(f"connection {doc['connection']!r} is not loaded")

    now = dt_util.utcnow()
    cursor = doc.get("cursor", {})
    how = cursor.get("format", "iso")
    try:
        keep = chart.keep_seconds(doc)
        oldest = int((now - timedelta(seconds=keep)).timestamp() * 1000)
        sent = chart.since(cursor, None, now, keep)
    except (TypeError, KeyError, AttributeError, OverflowError) as err:
        raise ValueError(f"invalid card or keep: {type(err).__name__}") from None
    tokens = {"cursor": sent, "now": chart.fmt(now, "iso" if how == "raw" else how)}
    params = chart.fill(doc["params"], tokens)
    payload = chart.fill(doc.get("payload"), tokens)

    data = await fetch.request(
        hass,
        entry,
        doc["method"],
        doc["resource"],
        headers=doc["headers"],
        params=params,
        payload=payload,
        timeout=doc["timeout"],
    )
    run = hass.async_add_executor_job
    records = await run(chart.select, doc["select"], data)
    if "jq" in doc:
        records = await fetch.run_jq(hass, doc["jq"], records)
    series, dropped = await run(
        _points, records, doc["map"], oldest, dt_util.get_default_time_zone()
    )
    found = await run(chart.variables, doc["variables"], data)
    newest = await run(_newest, cursor, data) if cursor else None

    headers, query = fetch.merge(entry.data, doc["headers"], params)
    own_headers, own_params = fetch.merge(entry.data, {}, {})
    request = {
        "method": doc["method"],
        "url": str(fetch.build_url(entry.data["url"], doc["resource"])),
        "headers": headers | dict.fromkeys(own_headers, fetch.REDACTED),
        "params": query | dict.fromkeys(own_params, fetch.REDACTED),
        "timeout": doc["timeout"],
    }
    if payload is not None:
        request["payload"] = payload

    # Secrets are replaced before anything is cut, so no partial one survives.
    shown = {}
    for name, points in list(series.items())[:SHOWN_SERIES]:
        shown[scrub(name)[:200]] = {
            "total": len(points),
            "latest": [
                _short(scrub([ts, *json.loads(points[ts])]))
                for ts in sorted(points)[-SHOWN:]
            ],
        }
    values = {k: _short(scrub(v)) for k, v in found.items()}
    chart_id = slugify(doc["name"])
    try:
        card = chart.build_card(
            chart_id, doc, f"sensor.cronchart_{chart_id}", list(shown), values
        )
    except (TypeError, KeyError, AttributeError) as err:
        raise ValueError(f"invalid card: {type(err).__name__}") from None
    return scrub(
        {
            "chart_id": chart_id,
            "request": request,
            "records": {
                "total": len(records),
                "first": [_short(scrub(r)) for r in records[:SHOWN]],
            },
            "points": {
                "total": sum(map(len, series.values())),
                "dropped_older_than_keep": dropped,
                "series_total": len(series),
                "series": shown,
            },
            "cursor": {"sent": sent, "next": newest},
            "keep": keep,
            "variables": values,
            "card": card,
        }
    )


@websocket_api.websocket_command(
    {
        probatio.Required("type"): "cronchart/preview",
        probatio.Required("yaml"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_preview(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Run a chart document once without saving anything."""
    scrub = fetch.scrubber(hass.config_entries.async_entries(DOMAIN))
    try:
        result = await _preview(hass, msg["yaml"], scrub)
    except (HomeAssistantError, ValueError) as err:
        raise HomeAssistantError(scrub(str(err))[:SHOWN_CHARS]) from None
    except Exception as err:  # noqa: BLE001 - a traceback could show secrets
        raise HomeAssistantError(f"preview failed: {type(err).__name__}") from None
    connection.send_result(msg["id"], result)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    websocket_api.async_register_command(hass, websocket_preview)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True
