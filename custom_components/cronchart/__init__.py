"""Chart any HTTP API or Home Assistant's statistics, polled on a cron schedule."""

import json
import logging
from pathlib import Path
from typing import Any

import probatio
from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import collection
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from . import chart, coordinator, document, fetch
from .const import DATA_CHARTS, DATA_DB, DOMAIN, SHOWN_CHARS
from .db import Database
from .guide import GUIDE, SEE_GUIDE

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.SENSOR]
_LOGGER = logging.getLogger(__name__)

SHOWN = 5
SHOWN_SERIES = 20
CARD = "cronchart-card.js"
CARD_URL = f"/{DOMAIN}/{CARD}"


def _short(value: Any, scrub) -> Any:
    # scrub first: a cut through a secret would no longer match it
    value = scrub(value)
    text = json.dumps(value)
    return value if len(text) <= SHOWN_CHARS else f"{text[:SHOWN_CHARS]}..."


def _sent(entry: ConfigEntry, request: dict) -> dict[str, Any]:
    if "statistics" in request:
        return {"statistics": request["statistics"], "period": request["period"]}
    headers, query = fetch.merge(
        entry.data, request["path"], request["headers"], request["params"]
    )
    own_headers, own_params = fetch.merge(entry.data, request["path"], {}, {})
    sent = {
        "method": request["method"],
        "url": str(fetch.build_url(entry.data["url"], request["path"])),
        "headers": headers | dict.fromkeys(own_headers, fetch.REDACTED),
        "params": query | dict.fromkeys(own_params, fetch.REDACTED),
        "timeout": request["timeout"],
    }
    if request["payload"] is not None:
        sent["payload"] = request["payload"]
    return sent


async def _preview(hass: HomeAssistant, msg: dict, scrub) -> dict[str, Any]:
    """Run a chart document once without saving anything."""
    doc = document.parse(msg["yaml"])
    entry = hass.config_entries.async_entry_for_domain_unique_id(
        DOMAIN, doc["connection"]
    )
    if entry is None:
        raise ValueError(f"unknown connection {doc['connection']!r}")
    if entry.state is not ConfigEntryState.LOADED:
        raise ValueError(f"connection {doc['connection']!r} is not loaded")

    got = await coordinator.async_collect(hass, entry, doc)
    series = got.series

    sent = {name: _sent(entry, r) for name, r in got.requests.items()}

    shown = {}
    for name, points in list(series.items())[:SHOWN_SERIES]:
        shown[scrub(name)[:200]] = {
            "total": len(points),
            "latest": [
                _short([ts, *json.loads(points[ts])], scrub)
                for ts in sorted(points)[-SHOWN:]
            ],
        }
    values = {k: _short(v, scrub) for k, v in got.variables.items()}
    chart_id = doc["chart"]
    try:
        chart.build_card(chart_id, doc, "sensor.preview", list(shown), values)
    except (TypeError, KeyError, AttributeError) as err:
        raise ValueError(f"invalid card: {type(err).__name__}") from None
    if "map" not in doc:
        del values["records"]  # already shown as `records`
    return scrub(
        {
            "chart_id": chart_id,
            **({"request": sent[None]} if None in sent else {"requests": sent}),
            "records": {
                "total": len(got.records),
                "first": [_short(r, scrub) for r in got.records[:SHOWN]],
            },
            "points": {
                "total": sum(map(len, series.values())),
                "dropped_older_than_keep": got.dropped,
                "series_total": len(series),
                "series": shown,
            },
            "cursor": {"sent": got.sent, "next": got.newest},
            "keep": got.keep,
            "variables": values,
            **({"response": got.response} if msg["full"] else {}),
        }
    )


def _stored_chart(hass: HomeAssistant, chart_id: str) -> tuple[str, dict]:
    item = hass.data[DATA_CHARTS].data.get(chart_id)
    if item is None:
        raise ValueError(f"unknown chart {chart_id!r}")
    doc = document.parse(item["yaml"])
    # without the entry its secrets cannot be scrubbed from the stored data
    if not hass.config_entries.async_entry_for_domain_unique_id(
        DOMAIN, doc["connection"]
    ):
        raise ValueError(f"connection {doc['connection']!r} was removed")
    return item["yaml"], doc


def _series(names: list[str], scrub) -> dict[str, str]:
    shown: dict[str, str] = {}
    for name in names:
        alias, number = scrub(name), 1
        while alias in shown:
            number += 1
            alias = f"{scrub(name)} {number}"
        shown[alias] = name
    return shown


async def _card(hass: HomeAssistant, msg: dict, scrub) -> dict[str, Any]:
    chart_id = msg["chart"]
    text, doc = _stored_chart(hass, chart_id)
    entity = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, chart_id)
    if entity is None:
        raise ValueError(
            f"chart {chart_id!r} has no sensor yet: is its connection loaded?"
        )
    state, names, revision = await coordinator.async_stored(
        hass.data[DATA_DB], chart_id, text
    )
    # scrub the parts, not the result: a secret must not rewrite the generated code
    try:
        card = chart.build_card(
            chart_id,
            doc | {"card": scrub(doc["card"])},
            entity,
            list(_series(names, scrub)),
            scrub(state.variables if state else {}),
        )
    except (TypeError, KeyError, AttributeError) as err:
        raise ValueError(f"invalid card: {type(err).__name__}") from None
    return {"entity": entity, "revision": revision, "card": card}


async def _rows(hass: HomeAssistant, msg: dict, scrub) -> list:
    chart_id, wanted = msg["chart"], str(msg["series"])
    _stored_chart(hass, chart_id)
    db = hass.data[DATA_DB]
    name = _series(await db.async_series(chart_id), scrub).get(wanted)
    if name is None:
        return []
    points = []
    for ts, stored in await db.async_rows(chart_id, name, msg["start"], msg["end"]):
        value, *label = json.loads(stored)
        points.append([ts, scrub(value), *map(scrub, label)])
    return points


class _IdOnly:
    """Answers a save with the chart's id: the caller has just sent the YAML."""

    def __init__(self, connection: websocket_api.ActiveConnection) -> None:
        self.send_error = connection.send_error
        self._send_result = connection.send_result

    def send_result(self, msg_id: int, item: dict) -> None:
        self._send_result(msg_id, {"id": item["id"]})


class _ChartCommands(collection.DictStorageCollectionWebsocket):
    async def ws_create_item(self, hass, connection, msg) -> None:
        await super().ws_create_item(hass, _IdOnly(connection), msg)

    async def ws_update_item(self, hass, connection, msg) -> None:
        await super().ws_update_item(hass, _IdOnly(connection), msg)


def _command(run, schema: dict, *decorators):

    async def handle(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        scrub = fetch.scrubber(hass.config_entries.async_entries(DOMAIN))
        try:
            result = await run(hass, msg, scrub)
        except (HomeAssistantError, ValueError) as err:
            raise HomeAssistantError(scrub(str(err))[:SHOWN_CHARS]) from None
        except Exception as err:  # noqa: BLE001 - a traceback could show secrets
            name = msg["type"].partition("/")[2]
            raise HomeAssistantError(f"{name} failed: {type(err).__name__}") from None
        connection.send_result(msg["id"], result)

    handle = websocket_api.async_response(handle)
    for decorator in decorators:
        handle = decorator(handle)
    return websocket_api.websocket_command(schema)(handle)


COMMANDS = (
    _command(
        _preview,
        {
            probatio.Required("type"): "cronchart/preview",
            probatio.Required("yaml", description=GUIDE): str,
            probatio.Optional(
                "full",
                default=False,
                description="Also return the whole response, e.g. to render the chart. Can be large.",
            ): bool,
        },
        websocket_api.require_admin,
    ),
    _command(
        _card,
        {
            probatio.Required("type"): "cronchart/card",
            probatio.Required("chart"): str,
        },
    ),
    _command(
        _rows,
        {
            probatio.Required("type"): "cronchart/rows",
            probatio.Required("chart"): str,
            probatio.Required("series"): probatio.Any(str, int, float, None),
            probatio.Required("start"): probatio.Any(int, float),
            probatio.Required("end"): probatio.Any(int, float),
        },
    ),
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    db = hass.data[DATA_DB] = await Database.async_open(hass)

    async def close(event: Event) -> None:
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            for chart_coordinator in entry.runtime_data.values():
                await chart_coordinator.async_shutdown()
        await db.async_close()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, close)
    charts = hass.data[DATA_CHARTS] = document.ChartCollection(hass, db)
    await charts.async_load()
    _ChartCommands(
        charts,
        f"{DOMAIN}/charts",
        "chart",
        {probatio.Required("yaml", description=SEE_GUIDE): str},
        {probatio.Required("yaml", description=SEE_GUIDE): str},
        admin_only=True,
    ).async_setup(hass)
    for command in COMMANDS:
        websocket_api.async_register_command(hass, command)
    version = (await async_get_integration(hass, DOMAIN)).version
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(Path(__file__).parent / CARD), False)]
    )
    add_extra_js_url(hass, f"{CARD_URL}?v={version}")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    scrub = fetch.scrubber(hass.config_entries.async_entries(DOMAIN))
    coordinators = entry.runtime_data = {}
    for chart_id, item in list(hass.data[DATA_CHARTS].data.items()):
        try:
            doc = document.parse(item["yaml"])
        except ValueError:
            continue
        if doc["connection"] != entry.unique_id:
            continue
        try:
            document.check(doc, entry.data["url"])
        except (HomeAssistantError, ValueError) as err:
            _LOGGER.error(
                "Chart %s skipped: %s", chart_id, scrub(str(err))[:SHOWN_CHARS]
            )
            continue
        one = coordinator.ChartCoordinator(hass, entry, chart_id, item, doc)
        one.data = await one.async_snapshot()
        coordinators[chart_id] = one
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    for one in coordinators.values():
        await one.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
