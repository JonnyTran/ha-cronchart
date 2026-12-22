"""Chart any HTTP API, polled on a cron schedule."""

import json
import logging
from typing import Any

import probatio
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import collection
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import slugify

from . import chart, coordinator, document, fetch
from .const import DATA_CHARTS, DATA_DB, DOMAIN, SHOWN_CHARS
from .db import Database

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.SENSOR]
_LOGGER = logging.getLogger(__name__)

SHOWN = 5
SHOWN_SERIES = 20


def _short(value: Any, scrub) -> Any:
    # scrub first: a cut through a secret would no longer match it
    value = scrub(value)
    text = json.dumps(value)
    return value if len(text) <= SHOWN_CHARS else f"{text[:SHOWN_CHARS]}..."


async def _preview(hass: HomeAssistant, text: str, scrub) -> dict[str, Any]:
    doc = document.parse(text)
    entry = hass.config_entries.async_entry_for_domain_unique_id(
        DOMAIN, doc["connection"]
    )
    if entry is None:
        raise ValueError(f"unknown connection {doc['connection']!r}")
    if entry.state is not ConfigEntryState.LOADED:
        raise ValueError(f"connection {doc['connection']!r} is not loaded")

    got = await coordinator.async_collect(hass, entry, doc)
    series = got.series

    headers, query = fetch.merge(entry.data, doc["headers"], got.params)
    own_headers, own_params = fetch.merge(entry.data, {}, {})
    request = {
        "method": doc["method"],
        "url": str(fetch.build_url(entry.data["url"], doc["resource"])),
        "headers": headers | dict.fromkeys(own_headers, fetch.REDACTED),
        "params": query | dict.fromkeys(own_params, fetch.REDACTED),
        "timeout": doc["timeout"],
    }
    if got.payload is not None:
        request["payload"] = got.payload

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
    db = hass.data[DATA_DB] = await Database.async_open(hass)

    async def close(event: Event) -> None:
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            for chart_coordinator in entry.runtime_data.values():
                await chart_coordinator.async_shutdown()
        await db.async_close()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, close)
    charts = hass.data[DATA_CHARTS] = document.ChartCollection(hass, db)
    await charts.async_load()
    collection.DictStorageCollectionWebsocket(
        charts,
        f"{DOMAIN}/charts",
        "chart",
        {probatio.Required("yaml"): str},
        {probatio.Required("yaml"): str},
        admin_only=True,
    ).async_setup(hass)
    websocket_api.async_register_command(hass, websocket_preview)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    scrub = fetch.scrubber(hass.config_entries.async_entries(DOMAIN))
    coordinators = entry.runtime_data = {}
    for chart_id, item in list(hass.data[DATA_CHARTS].data.items()):
        try:
            doc = document.parse(item["yaml"])
        except ValueError:
            continue  # the collection logged it when loading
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
