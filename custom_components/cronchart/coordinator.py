"""Fetching one chart, on cron, and storing what it needs."""

import hashlib
import json
import logging
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from cronsim import CronSim
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import chart, document, fetch
from .const import DATA_CHARTS, DATA_DB, DOMAIN, SHOWN_CHARS
from .db import Database, State

_LOGGER = logging.getLogger(__name__)


class Collected(NamedTuple):
    now: datetime
    keep: float
    oldest: int
    sent: Any
    requests: dict[str | None, dict]
    response: Any
    records: list
    series: dict[str, dict[int, str]]
    dropped: int
    variables: dict
    newest: Any


def _newest(cursor: dict, data: Any) -> Any:
    found = chart.select(cursor["select"], data)
    how = cursor.get("format", "iso")
    if not found or how == "raw":
        return found[-1] if found else None
    try:
        return max(found, key=lambda value: chart.cursor_dt(value, how))
    except (ValueError, TypeError, OverflowError, OSError):
        raise ValueError("cursor.select: a value is not a date") from None


def _points(records: list, mapping: dict, oldest: int, tz) -> tuple[dict, int]:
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


async def async_extract(
    hass: HomeAssistant, doc: dict, data: Any, oldest: int
) -> tuple[list, dict[str, dict[int, str]], int, dict]:
    """What a chart keeps of a response: records, points, dropped points, variables."""
    run = hass.async_add_executor_job
    records = await run(chart.select, doc["select"], data) if "select" in doc else data
    if "jq" in doc:
        records = await fetch.run_jq(hass, doc["jq"], records)
    elif not isinstance(records, list):
        records = [records]
    variables = await run(chart.variables, doc["variables"], data)
    if "map" not in doc:
        return records, {}, 0, variables | {"records": records}
    series, dropped = await run(
        _points, records, doc["map"], oldest, dt_util.get_default_time_zone()
    )
    return records, series, dropped, variables


async def async_collect(
    hass: HomeAssistant, entry: ConfigEntry, doc: dict, saved: Any = None
) -> Collected:
    """Run a chart document from the saved cursor, storing nothing."""
    now = dt_util.utcnow()
    cursor = doc.get("cursor", {})
    how = cursor.get("format", "iso")
    keep = document.check(doc, entry.data["url"])
    oldest = int((now - timedelta(seconds=keep)).timestamp() * 1000)
    sent = chart.since(cursor, saved, now, keep)
    tokens = {"cursor": sent, "now": chart.fmt(now, "iso" if how == "raw" else how)}
    requests = {
        name: request
        if "statistics" in request
        else request
        | {
            "params": chart.fill(request["params"], tokens),
            "payload": chart.fill(request.get("payload"), tokens),
        }
        for name, request in document.requests(doc).items()
    }
    # one after the other: the first failure stops the run, and rate limits are shared
    answers = {
        name: await fetch.statistics(
            hass,
            request["statistics"],
            request["period"],
            now - timedelta(seconds=keep),
        )
        if "statistics" in request
        else await fetch.request(
            hass,
            entry,
            request["method"],
            request["path"],
            headers=request["headers"],
            params=request["params"],
            payload=request["payload"],
            timeout=request["timeout"],
        )
        for name, request in requests.items()
    }
    data = answers if "requests" in doc else answers[None]
    records, series, dropped, variables = await async_extract(hass, doc, data, oldest)
    newest = (
        await hass.async_add_executor_job(_newest, cursor, data) if cursor else None
    )
    return Collected(
        now, keep, oldest, sent, requests, data, records, series, dropped,
        variables, newest,
    )


def next_run(cron: str, after: datetime) -> datetime:
    """The first cron time after a moment, in HA's time zone."""
    times = CronSim(cron, after.astimezone(dt_util.get_default_time_zone()))
    # in the repeated DST hour cronsim can yield a time that has already passed
    return next(t for t in times if t.timestamp() > after.timestamp())


class Snapshot(NamedTuple):
    """What the sensor shows: the stored data, not the last attempt."""

    last_run: int | None
    cursor: Any
    rows: int
    revision: str


async def async_stored(
    db: Database, chart_id: str, text: str
) -> tuple[State | None, list[str], str]:
    """A chart's stored state and series names, and the revision cards watch."""
    state = await db.async_state(chart_id)
    names = await db.async_series(chart_id)
    stored = [text, names, state.variables if state else {}]
    digest = hashlib.sha256(json.dumps(stored, sort_keys=True).encode())
    return state, names, digest.hexdigest()[:12]


class ChartCoordinator(DataUpdateCoordinator[Snapshot]):
    """One chart. It has no interval: cron, catch-up and retry refresh it."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        chart_id: str,
        item: dict,
        doc: dict,
    ) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} {chart_id}"
        )
        self.chart_id = chart_id
        self.doc = doc
        self.sensor = None
        self._item = item
        self._unsub_cron: CALLBACK_TYPE | None = None
        self._unsub_retry: CALLBACK_TYPE | None = None
        self._retrying = False

    async def async_start(self) -> None:
        """Schedule cron and catch up once if a run was missed."""
        self._schedule_cron()
        last_run = self.data.last_run
        if last_run is None or next_run(
            self.doc["cron"], dt_util.utc_from_timestamp(last_run)
        ) <= dt_util.utcnow():
            self._start_tick()

    async def async_shutdown(self) -> None:
        for unsub in (self._unsub_cron, self._unsub_retry):
            if unsub:
                unsub()
        self._unsub_cron = self._unsub_retry = None
        await super().async_shutdown()

    @callback
    def _start_tick(self) -> None:
        # the coordinator's lock keeps ticks from overlapping; unload cancels the task
        self.config_entry.async_create_background_task(
            self.hass, self.async_refresh(), f"{self.name} tick"
        )

    @callback
    def _schedule_cron(self, fired: datetime | None = None) -> None:
        now = dt_util.utcnow()
        self._unsub_cron = async_track_point_in_utc_time(
            self.hass,
            self._cron_fired,
            dt_util.as_utc(next_run(self.doc["cron"], max(now, fired or now))),
        )

    @callback
    def _cron_fired(self, when: datetime) -> None:
        self._schedule_cron(when)
        self._start_tick()

    @callback
    def _retry(self, _: datetime) -> None:
        self._unsub_retry = None
        self._retrying = True
        self._start_tick()

    @callback
    def _schedule_retry(self, seconds: float) -> None:
        now = dt_util.utcnow()
        if seconds < (next_run(self.doc["cron"], now) - now).total_seconds():
            self._unsub_retry = async_track_point_in_utc_time(
                self.hass, self._retry, now + timedelta(seconds=seconds)
            )

    def _stale(self) -> bool:
        return self.hass.data[DATA_CHARTS].data.get(self.chart_id) is not self._item

    async def async_snapshot(self) -> Snapshot:
        db = self.hass.data[DATA_DB]
        state, _, revision = await async_stored(db, self.chart_id, self._item["yaml"])
        scrub = fetch.scrubber(self.hass.config_entries.async_entries(DOMAIN))
        return Snapshot(
            state.last_run if state else None,
            scrub(state.cursor) if state else None,
            await db.async_count(self.chart_id),
            revision,
        )

    async def _async_update_data(self) -> Snapshot:
        retrying, self._retrying = self._retrying, False
        if self._unsub_retry:
            self._unsub_retry()
            self._unsub_retry = None
        db = self.hass.data[DATA_DB]
        try:
            if self._stale():
                return self.data
            state = await db.async_state(self.chart_id)
            got = await async_collect(
                self.hass,
                self.config_entry,
                self.doc,
                state.cursor if state else None,
            )
            # no await between this check and the save: see Database.async_save
            if self._stale():
                return self.data
            await db.async_save(
                self.chart_id,
                got.series,
                got.newest,
                int(got.now.timestamp()),
                got.variables,
                got.oldest,
            )
            return await self.async_snapshot()
        except (HomeAssistantError, ValueError) as err:
            if (
                isinstance(err, fetch.RateLimited)
                and err.retry_after is not None
                and not retrying
            ):
                self._schedule_retry(err.retry_after)
            scrub = fetch.scrubber(self.hass.config_entries.async_entries(DOMAIN))
            raise UpdateFailed(scrub(str(err))[:SHOWN_CHARS]) from None
        except Exception as err:  # noqa: BLE001 - a traceback could show secrets
            raise UpdateFailed(f"tick failed: {type(err).__name__}") from None
