"""The chart document: its schema, its validation and its storage collection."""

import logging
import math
from datetime import datetime, timedelta
from typing import Any

import probatio
import yaml
from cronsim import CronSim, CronSimError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import collection
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import slugify

from . import chart, fetch, migrate
from .const import DOMAIN, SHOWN_CHARS
from .db import Database

_LOGGER = logging.getLogger(__name__)


def _scalar(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise probatio.Invalid("expected text or a number")
    return value


def _timeout(value: Any) -> float:
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 < value < math.inf
    ):
        return value
    raise probatio.Invalid("expected seconds above 0")


PERIODS = ["5minute", "hour", "day", "week", "month", "year"]
REQUEST = {
    probatio.Required("path"): str,
    probatio.Optional("method", default="GET"): probatio.In(["GET", "POST"]),
    probatio.Optional("params", default=dict): {str: probatio.Any(_scalar, [_scalar])},
    probatio.Optional("payload"): probatio.Any(dict, str),
    probatio.Optional("headers", default=dict): {str: _scalar},
    probatio.Optional("timeout", default=10): _timeout,
}
STATISTICS = {
    probatio.Required("statistics"): probatio.All(
        cv.ensure_list, [str], probatio.Length(min=1)
    ),
    probatio.Optional("period", default="hour"): probatio.In(PERIODS),
}
CHART = {
    probatio.Required("chart"): str,
    probatio.Optional("connection"): str,
    probatio.Required("cron"): str,
    probatio.Optional("cursor"): {
        probatio.Required("select"): str,
        probatio.Optional("format"): probatio.In(["iso", "date", "s", "ms", "raw"]),
        probatio.Optional("lag"): str,
        probatio.Optional("align"): probatio.In(["hour", "day"]),
        probatio.Optional("initial_value"): _scalar,
    },
    probatio.Optional("select"): str,
    probatio.Optional("jq"): str,
    probatio.Optional("map"): {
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


def _request(keys: dict):
    http = probatio.Schema(keys | REQUEST)
    statistics = probatio.Schema(keys | STATISTICS)

    def validate(value: Any) -> dict:
        if not isinstance(value, dict) or "statistics" not in value:
            return http(value)
        if both := sorted({str(k) for k in REQUEST} & value.keys()):
            raise probatio.Invalid(
                f"'statistics' reads Home Assistant's history and cannot have "
                f"{', '.join(both)}"
            )
        return statistics(value)

    return validate


REQUESTS = {
    probatio.Required("requests"): probatio.All(
        {cv.slug: _request({})}, probatio.Length(min=1)
    )
}
ONE_REQUEST = _request(CHART)
SEVERAL_REQUESTS = probatio.Schema(CHART | REQUESTS)


class _Loader(yaml.SafeLoader):
    pass


_Loader.yaml_implicit_resolvers = {
    first: [r for r in resolvers if r[0] != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def parse(text: str) -> dict[str, Any]:
    try:
        document = yaml.load(migrate.upgrade(text), Loader=_Loader)
    except yaml.MarkedYAMLError as err:
        line = f" at line {err.problem_mark.line + 1}" if err.problem_mark else ""
        raise ValueError(f"bad YAML{line}: {err.problem}") from None
    except (yaml.YAMLError, ValueError) as err:
        raise ValueError(f"bad YAML: {type(err).__name__}") from None
    several = isinstance(document, dict) and "requests" in document
    try:
        doc = (SEVERAL_REQUESTS if several else ONE_REQUEST)(document)
    except probatio.Invalid as err:
        raise ValueError(f"invalid chart: {err}") from None
    if doc["chart"] in ("", "unknown") or doc["chart"] != slugify(doc["chart"]):
        raise ValueError(
            "invalid chart: 'chart' must be lower case letters, digits and "
            "underscores, e.g. my_chart"
        )
    doc.setdefault("connection", doc["chart"])
    if "map" not in doc and "records" in doc["variables"]:
        raise ValueError(
            "invalid chart: without 'map', variables.records holds the records"
        )
    for request in requests(doc).values():
        if "statistics" in request:
            continue
        if request["method"] == "GET" and "payload" in request:
            raise ValueError("invalid chart: 'payload' needs method: POST")
        if any(k.lower() == "host" for k in request["headers"]):
            raise ValueError("invalid chart: the Host header cannot be set")
    cursor = doc.get("cursor", {})
    if cursor.get("format") == "raw" and "initial_value" not in cursor:
        raise ValueError("invalid chart: cursor format raw needs 'initial_value'")
    return doc


def requests(doc: dict) -> dict[str | None, dict]:
    """The chart's requests by name; a single one has no name."""
    return doc.get("requests") or {None: doc}


def check(doc: dict, url: str) -> float:
    """Everything that can be checked without a request; returns keep in seconds."""
    for request in requests(doc).values():
        if "statistics" not in request:
            fetch.build_url(url, request["path"])
    try:
        next(CronSim(doc["cron"], datetime(2020, 1, 1)))
    except (CronSimError, StopIteration):
        raise ValueError("invalid chart: 'cron' is not a cron expression") from None
    cursor = doc.get("cursor", {})
    if "select" in doc:
        chart.select(doc["select"], {})
    if cursor:
        chart.select(cursor["select"], {})
    chart.variables(doc["variables"], {})
    try:
        keep = chart.keep_seconds(doc)
        if not keep > 0:
            raise ValueError("invalid chart: 'keep' must be above 0")
        datetime(2020, 1, 1) - timedelta(seconds=keep)
        timedelta(seconds=chart.seconds(cursor.get("lag", "0s")))
        # one series name, so that all_series_config is checked too
        chart.build_card("chart", doc, "sensor.chart", ["value"], {})
    except (TypeError, KeyError, AttributeError, OverflowError) as err:
        raise ValueError(f"invalid card or keep: {type(err).__name__}") from None
    return keep


def _stored(item: dict) -> dict | None:
    try:
        return parse(item["yaml"])
    except ValueError:
        return None


class ChartCollection(collection.DictStorageCollection):
    """Charts as YAML text; a change reloads the chart's connection."""

    def __init__(self, hass: HomeAssistant, db: Database) -> None:
        super().__init__(Store(hass, 1, f"{DOMAIN}.charts"))
        self._db = db
        self._connections: dict[str, str | None] = {}
        self._pending_cursor_reset: set[str] = set()

    async def async_load(self) -> None:
        await super().async_load()
        scrub = fetch.scrubber(self.hass.config_entries.async_entries(DOMAIN))
        for chart_id, item in self.data.items():
            try:
                self._connections[chart_id] = parse(item["yaml"])["connection"]
            except ValueError as err:
                self._connections[chart_id] = None
                _LOGGER.error(
                    "Chart %s skipped: %s", chart_id, scrub(str(err))[:SHOWN_CHARS]
                )
        # added after loading, so that loading reloads nothing
        self.async_add_listener(self._changed)

    def _deserialize_item(self, data: dict) -> dict:
        # only in memory: the file keeps the old format until a chart is next saved
        return data | {"yaml": migrate.upgrade(data["yaml"])}

    def ids(self, connection: str) -> list[str]:
        """The charts of one connection."""
        return [
            chart_id
            for chart_id, item in self.data.items()
            if (doc := _stored(item)) and doc["connection"] == connection
        ]

    async def _validate(self, text: str, item: dict | None) -> dict:
        entries = self.hass.config_entries
        scrub = fetch.scrubber(entries.async_entries(DOMAIN))
        try:
            doc = parse(text)
            entry = entries.async_entry_for_domain_unique_id(DOMAIN, doc["connection"])
            # a chart whose connection was removed stays editable
            kept = (_stored(item) or {}).get("connection") if item else None
            if entry is None and doc["connection"] != kept:
                raise ValueError(f"unknown connection {doc['connection']!r}")
            check(doc, entry.data["url"] if entry else "http://removed.invalid")
            if "jq" in doc:
                try:
                    await fetch.run_jq(self.hass, doc["jq"], [])
                except fetch.JqSyntaxError:
                    raise
                except fetch.FetchError:
                    pass  # a program may fail on no records
        except (HomeAssistantError, ValueError) as err:
            raise ValueError(scrub(str(err))[:SHOWN_CHARS]) from None
        except Exception as err:  # noqa: BLE001 - a traceback could show secrets
            raise ValueError(f"cannot save chart: {type(err).__name__}") from None
        return doc

    async def _process_create_data(self, data: dict) -> dict:
        doc = await self._validate(data["yaml"], None)
        # no await from here to the insert, or core would add a "_2" suffix
        if doc["chart"] in self.data:
            raise ValueError(f"a chart named {doc['chart']!r} already exists")
        return {"yaml": migrate.upgrade(data["yaml"])}

    def _get_suggested_id(self, info: dict) -> str:
        return parse(info["yaml"])["chart"]

    async def _update_data(self, item: dict, update_data: dict) -> dict:
        chart_id = item["id"]
        doc = await self._validate(update_data["yaml"], item)
        if (current := self.data.get(chart_id)) is None:
            raise collection.ItemNotFound(chart_id)
        if doc["chart"] != chart_id:
            raise ValueError(
                f"'chart' must stay {chart_id!r}: to rename, delete and create it"
            )
        old = _stored(current)
        if old is None or chart.needs_reset(old, doc):
            self._pending_cursor_reset.add(chart_id)
        return current | {"yaml": migrate.upgrade(update_data["yaml"])}

    async def _changed(self, change_type: str, chart_id: str, item: dict) -> None:
        connection = (_stored(item) or {}).get("connection")
        before = self._connections.pop(chart_id, None)
        if change_type == collection.CHANGE_REMOVED:
            self._pending_cursor_reset.discard(chart_id)
            await self._db.async_delete(chart_id)
            registry = er.async_get(self.hass)
            if entity_id := registry.async_get_entity_id("sensor", DOMAIN, chart_id):
                registry.async_remove(entity_id)
        else:
            self._connections[chart_id] = connection
            # after the new item is in place: see Database.async_save
            if chart_id in self._pending_cursor_reset:
                self._pending_cursor_reset.discard(chart_id)
                await self._db.async_reset_cursor(chart_id)
        entries = self.hass.config_entries
        if before and before != connection:
            old = entries.async_entry_for_domain_unique_id(DOMAIN, before)
            if old and old.state is ConfigEntryState.LOADED:
                moved = old.runtime_data.get(chart_id)
                # or the new entry could load first and find the entity id taken
                if moved and moved.sensor:
                    await moved.sensor.async_remove()
        for name in {before, connection} - {None}:
            if entry := entries.async_entry_for_domain_unique_id(DOMAIN, name):
                entries.async_schedule_reload(entry.entry_id)
