"""Ticks, the cron timer, sensors and backups."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from zoneinfo import ZoneInfo

import pytest
from aiohttp import web
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from test_preview import api  # noqa: F401 - the local HTTP server fixture

from custom_components.cronchart import backup, coordinator, db, fetch
from custom_components.cronchart.const import DATA_CHARTS, DATA_DB, DOMAIN

SECRET = "s3cret-key-123"
ENTITY = "sensor.cronchart_api_usage"
YEARLY = "0 0 1 1 *"


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations, socket_enabled):
    pass


def _ago(**delta):
    return (datetime.now(UTC) - timedelta(**delta)).replace(microsecond=0).isoformat()


class Usage:
    """Records that the server filters by 'since', as a real API would."""

    def __init__(self, api):
        self.records = [{"date": _ago(hours=2), "tokens": 5}]
        self.meta = {"currency": "USD"}
        self.since = []
        api.reply = self.reply
        self.seen = api.seen

    def reply(self, request):
        since = request.query["since"]
        self.since.append(since)
        found = [
            r for r in self.records
            if datetime.fromisoformat(r["date"]) >= datetime.fromisoformat(since)
        ]
        return web.json_response({"data": found, "meta": self.meta})


@pytest.fixture
def usage(api):  # noqa: F811
    return Usage(api)


def _yaml(**changes):
    return json.dumps(
        {
            "name": "API usage",
            "connection": "my_api",
            "resource": "/usage",
            "cron": YEARLY,
            "params": {"since": "{{ cursor }}"},
            "cursor": {"select": "$.data[*].date"},
            "select": "$.data[*]",
            "map": {"x": "date", "y": "tokens"},
            "variables": {"currency": "$.meta.currency"},
            "card": {"graph_span": "30d"},
        }
        | changes
    )


def _connection(hass, url, unique_id="my_api"):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=unique_id,
        unique_id=unique_id,
        data={
            "url": url,
            "headers": {"X-API-Key": SECRET},
            "params": {},
            "username": "",
            "password": "",
        },
    )
    entry.add_to_hass(hass)
    return entry


async def _settle(hass):
    await hass.async_block_till_done(wait_background_tasks=True)


async def _start(hass, api, **changes):  # noqa: F811
    entry = _connection(hass, api.url)
    assert await async_setup_component(hass, DOMAIN, {})
    await _create(hass, **changes)
    return entry


async def _create(hass, **changes):
    await hass.data[DATA_CHARTS].async_create_item({"yaml": _yaml(**changes)})
    await _settle(hass)


async def _edit(hass, **changes):
    await hass.data[DATA_CHARTS].async_update_item(
        "api_usage", {"yaml": _yaml(**changes)}
    )
    await _settle(hass)


async def _tick(hass, entry):
    await entry.runtime_data["api_usage"].async_refresh()
    await _settle(hass)


async def _rows(hass):
    found = await hass.data[DATA_DB].async_rows("api_usage", "tokens", 0, 2**62)
    return [json.loads(point)[0] for _, point in found]


async def _state(hass):
    return await hass.data[DATA_DB].async_state("api_usage")


def _attributes(hass):
    return hass.states.get(ENTITY).attributes


async def test_first_tick_and_second_tick_sends_the_cursor(hass, api, usage):  # noqa: F811
    entry = await _start(
        hass, api, cursor={"select": "$.data[*].date", "lag": "1h"}
    )
    assert len(usage.since) == 1
    state = await _state(hass)
    assert state.cursor == usage.records[0]["date"]
    assert state.variables == {"currency": "USD"}
    sensor = hass.states.get(ENTITY)
    assert datetime.fromisoformat(sensor.state).timestamp() == state.last_run
    assert sensor.attributes["friendly_name"] == "API usage"
    assert sensor.attributes["cursor"] == state.cursor
    assert sensor.attributes["rows"] == 1
    registered = er.async_get(hass).async_get(ENTITY)
    assert registered.unique_id == "api_usage"
    assert registered.config_entry_id == entry.entry_id

    await _tick(hass, entry)
    sent = datetime.fromisoformat(usage.since[1])
    assert sent == datetime.fromisoformat(state.cursor) - timedelta(hours=1)


async def test_partial_day_is_refetched(hass, api, usage):  # noqa: F811
    day = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d")
    usage.records = [{"date": f"{day}T01:00:00+00:00", "tokens": 5}]
    entry = await _start(
        hass,
        api,
        cursor={"select": "$.data[*].date", "align": "day"},
        jq='group_by(.date[:10]) | map({date: (.[0].date[:10] + "T00:00:00Z"),'
        " tokens: (map(.tokens) | add)})",
    )
    assert await _rows(hass) == [5]
    usage.records.append({"date": f"{day}T02:00:00+00:00", "tokens": 7})
    await _tick(hass, entry)
    assert usage.since[-1] == f"{day}T00:00:00Z"
    assert await _rows(hass) == [12]


async def test_epoch_cursor_sent_as_text_by_the_api(hass, api):  # noqa: F811
    now = int(datetime.now(UTC).timestamp())
    api.reply = lambda request: web.json_response(
        {"data": [{"date": now - 60, "tokens": 1, "at": str(now - 60)}]}
    )
    entry = await _start(
        hass, api, cursor={"select": "$.data[*].at", "format": "s"}, variables={}
    )
    await _tick(hass, entry)
    assert api.seen[1][0].query["since"] == str(now - 60)


async def test_failure_keeps_everything_and_logs_once(
    hass, api, usage, caplog, monkeypatch  # noqa: F811
):
    entry = await _start(hass, api)
    before, shown = await _state(hass), hass.states.get(ENTITY)
    caplog.set_level(logging.DEBUG)

    api.reply = lambda request: web.Response(status=500, text=SECRET)
    await _tick(hass, entry)
    await _tick(hass, entry)
    assert await _state(hass) == before
    assert await _rows(hass) == [5]
    sensor = hass.states.get(ENTITY)
    assert sensor.state == shown.state
    assert sensor.attributes == shown.attributes
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert [r.getMessage() for r in errors] == [
        "Error fetching cronchart api_usage data: HTTP 500 from /v1/usage"
    ]

    async def explode(*args):
        raise RuntimeError(f"boom {SECRET}")

    api.reply = usage.reply
    await _tick(hass, entry)
    monkeypatch.setattr(coordinator, "async_collect", explode)
    await _tick(hass, entry)
    assert "tick failed: RuntimeError" in caplog.text
    assert SECRET not in caplog.text


async def test_failed_jq_or_bad_record_saves_nothing(hass, api, usage):  # noqa: F811
    entry = await _start(hass, api)
    before = await _state(hass)
    usage.records.append({"date": _ago(minutes=1)})
    await _tick(hass, entry)
    assert await _state(hass) == before
    assert await _rows(hass) == [5]
    assert entry.runtime_data["api_usage"].last_update_success is False


async def test_secrets_are_scrubbed_from_attributes(hass, api, usage, caplog):  # noqa: F811
    await _start(
        hass,
        api,
        cursor={"select": "$.meta.next", "format": "raw", "initial_value": _ago(days=1)},
    )
    usage.meta = {"next": f"page-{SECRET}", "currency": SECRET}
    await _tick(hass, hass.config_entries.async_entries(DOMAIN)[0])
    assert (await _state(hass)).cursor == f"page-{SECRET}"
    assert _attributes(hass)["cursor"] == f"page-{fetch.REDACTED}"
    assert SECRET not in str(hass.states.get(ENTITY).as_dict())
    assert SECRET not in caplog.text


async def test_401_starts_reauth_and_saves_nothing(hass, api):  # noqa: F811
    api.reply = lambda request: web.Response(status=401)
    await _start(hass, api)
    assert await _state(hass) is None
    assert hass.states.get(ENTITY).state == "unknown"
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_prune_at_keep(hass, api, usage):  # noqa: F811
    usage.records = [
        {"date": _ago(days=3), "tokens": 1},
        {"date": _ago(hours=1), "tokens": 2},
    ]
    entry = await _start(hass, api, keep="7d")
    assert await _rows(hass) == [1, 2]
    await _edit(hass, keep="2d")
    await _tick(hass, entry)
    assert await _rows(hass) == [2]


async def test_edits(hass, api, usage):  # noqa: F811
    await _start(hass, api)
    state = await _state(hass)
    await _edit(hass, cron="0 0 2 1 *", name="Renamed", card={"graph_span": "7d"})
    assert len(usage.since) == 1
    assert await _state(hass) == state
    assert _attributes(hass)["friendly_name"] == "Renamed"

    usage.records = []
    await _edit(hass, resource="/other")
    assert [r.path for r, _ in usage.seen] == ["/v1/usage", "/v1/other"]
    assert await _rows(hass) == [5]


async def test_reset_refetches_even_if_the_new_request_fails(hass, api, usage):  # noqa: F811
    await _start(hass, api)
    api.reply = lambda request: web.Response(status=500)
    await _edit(hass, resource="/other")
    state = await _state(hass)
    assert (state.cursor, state.last_run) == (None, None)
    assert hass.states.get(ENTITY).state == "unknown"
    assert await _rows(hass) == [5]


@pytest.mark.parametrize(("hours", "requests"), [(72, 1), (0, 0)])
async def test_catch_up_once(hass, api, usage, hours, requests):  # noqa: F811
    entry = await _start(hass, api, cron="0 * * * *")
    assert await hass.config_entries.async_unload(entry.entry_id)
    last_run = int((datetime.now(UTC) - timedelta(hours=hours)).timestamp())
    await hass.data[DATA_DB].async_save("api_usage", {}, None, last_run, {}, 0)
    usage.since.clear()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _settle(hass)
    assert len(usage.since) == requests


async def test_restart_keeps_rows_and_revision(hass, api, usage):  # noqa: F811
    entry = await _start(hass, api)
    before = hass.states.get(ENTITY)
    assert await hass.config_entries.async_unload(entry.entry_id)
    old = hass.data[DATA_DB]
    await old.async_close()
    hass.data[DATA_DB] = await db.Database.async_open(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _settle(hass)
    after = hass.states.get(ENTITY)
    assert len(usage.since) == 1
    assert (after.state, after.attributes) == (before.state, before.attributes)
    assert await _rows(hass) == [5]


async def test_revision(hass, api, usage):  # noqa: F811
    entry = await _start(
        hass, api, map={"x": "date", "y": "tokens", "split_by": "model"}, jq=
        'map(.model //= "a")'
    )
    first = _attributes(hass)["revision"]
    usage.records.append({"date": _ago(minutes=30), "tokens": 1})
    await _tick(hass, entry)
    assert (_attributes(hass)["rows"], _attributes(hass)["revision"]) == (2, first)

    usage.records.append({"date": _ago(minutes=20), "tokens": 1, "model": "b"})
    await _tick(hass, entry)
    series = _attributes(hass)["revision"]
    assert series != first

    usage.meta = {"currency": "EUR"}
    await _tick(hass, entry)
    variables = _attributes(hass)["revision"]
    assert variables != series

    await _edit(hass, map={"x": "date", "y": "tokens", "split_by": "model"},
                jq='map(.model //= "a")', card={"graph_span": "7d"})
    assert _attributes(hass)["revision"] != variables


async def test_cron_fires_and_schedules_the_next(hass, api, usage, freezer):  # noqa: F811
    freezer.move_to("2026-12-22T10:00:30+00:00")
    usage.records = []
    await _start(hass, api, cron="*/15 * * * *")
    assert len(usage.since) == 1
    for minute, count in ((14, 1), (15, 2), (29, 2), (30, 3), (45, 4)):
        when = datetime(2026, 12, 22, 10, minute, 1, tzinfo=UTC)
        freezer.move_to(when)
        async_fire_time_changed(hass, when)
        await _settle(hass)
        assert len(usage.since) == count, minute


@pytest.mark.parametrize(
    ("cron", "start", "expected"),
    [
        # 02:30 does not exist on 2027-03-14: it runs once, at 03:00
        ("30 2 * * *", "2027-03-13T03:00-08:00",
         ["2027-03-14T03:00-07:00", "2027-03-15T02:30-07:00"]),
        # 01:30 happens twice on 2026-11-01: it runs once
        ("30 1 * * *", "2026-11-01T00:00-07:00",
         ["2026-11-01T01:30-07:00", "2026-11-02T01:30-08:00"]),
        ("*/30 * * * *", "2026-11-01T01:00-07:00",
         ["2026-11-01T01:30-07:00", "2026-11-01T01:00-08:00",
          "2026-11-01T01:30-08:00", "2026-11-01T02:00-08:00"]),
        ("0 9 * * *", "2026-12-22T16:00+00:00", ["2026-12-22T09:00-08:00"]),
    ],
)
async def test_dst(hass, cron, start, expected):
    await hass.config.async_set_time_zone("America/Los_Angeles")
    when = datetime.fromisoformat(start)
    for wanted in expected:
        when = coordinator.next_run(cron, when)
        assert when.tzinfo == ZoneInfo("America/Los_Angeles")
        assert when.timestamp() == datetime.fromisoformat(wanted).timestamp()


async def test_next_run_is_always_later_in_the_repeated_hour(hass):
    await hass.config.async_set_time_zone("America/Los_Angeles")
    start = datetime(2026, 11, 1, 7, 50, tzinfo=UTC)
    for minute in range(150):
        after = start + timedelta(minutes=minute)
        for cron in ("30 1 * * *", "*/15 * * * *", "10,40 1 * * *"):
            assert coordinator.next_run(cron, after).timestamp() > after.timestamp()


def _limited(after):
    headers = {} if after is None else {"Retry-After": after}
    return lambda request: web.Response(status=429, headers=headers)


async def _after(hass, freezer, seconds):
    freezer.tick(seconds)
    async_fire_time_changed(hass, dt_util.utcnow())
    await _settle(hass)


@pytest.mark.parametrize(
    ("header", "cron", "retries"),
    [
        ("30", YEARLY, 1),
        ("date", YEARLY, 1),
        (None, YEARLY, 0),
        ("soon", YEARLY, 0),
        ("7200", "0 * * * *", 0),
        ("9" * 400, YEARLY, 0),
    ],
)
async def test_429_retries_once(hass, api, freezer, header, cron, retries):  # noqa: F811
    freezer.move_to("2026-12-22T10:30:00+00:00")
    if header == "date":
        header = format_datetime(datetime(2026, 12, 22, 10, 30, 30, tzinfo=UTC), True)
    api.reply = _limited(header)
    await _start(hass, api, cron=cron, params={}, cursor={"select": "$.a"})
    assert len(api.seen) == 1
    await _after(hass, freezer, 25)
    assert len(api.seen) == 1
    await _after(hass, freezer, 10)
    assert len(api.seen) == 1 + retries
    await _after(hass, freezer, 60)
    assert len(api.seen) == 1 + retries


def test_retry_after():
    assert fetch._retry_after("0") == 0
    assert fetch._retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0
    for bad in ("not given", "-1", "1.5", "²", "Wed, 99 Foo"):
        assert fetch._retry_after(bad) is None


async def test_unload_cancels_the_running_tick_and_timers(
    hass, api, usage, freezer  # noqa: F811
):
    freezer.move_to("2026-12-22T10:00:30+00:00")
    arrived, release = asyncio.Event(), asyncio.Event()

    async def hang(request):
        arrived.set()
        await release.wait()
        return usage.reply(request)

    api.reply = hang
    entry = _connection(hass, api.url)
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.data[DATA_CHARTS].async_create_item(
        {"yaml": _yaml(cron="*/15 * * * *")}
    )
    await arrived.wait()
    async with asyncio.timeout(5):
        assert await hass.config_entries.async_unload(entry.entry_id)
    release.set()
    await _after(hass, freezer, 3600)
    assert len(api.seen) == 1
    assert await _state(hass) is None


async def test_stop_cancels_timers(hass, api, usage, freezer):  # noqa: F811
    freezer.move_to("2026-12-22T10:00:30+00:00")
    await _start(hass, api, cron="*/15 * * * *")
    hass.bus.async_fire("homeassistant_stop")
    await _settle(hass)
    await _after(hass, freezer, 3600)
    assert len(usage.since) == 1


async def test_ticks_do_not_overlap(hass, api, usage):  # noqa: F811
    entry = await _start(hass, api)
    active, most = 0, 0

    async def slow(request):
        nonlocal active, most
        active += 1
        most = max(most, active)
        await asyncio.sleep(0.05)
        active -= 1
        return usage.reply(request)

    api.reply = slow
    one = entry.runtime_data["api_usage"]
    await asyncio.gather(one.async_refresh(), one.async_refresh())
    assert (most, len(usage.seen)) == (1, 3)


@pytest.mark.parametrize("change", ["delete", "edit"])
async def test_stale_tick_is_dropped(hass, api, usage, change, monkeypatch):  # noqa: F811
    entry = await _start(hass, api)
    one = entry.runtime_data["api_usage"]
    before = await _state(hass)
    # keep the old coordinator alive past the change
    monkeypatch.setattr(hass.config_entries, "async_schedule_reload", lambda _: None)
    arrived, release = asyncio.Event(), asyncio.Event()

    async def hang(request):
        arrived.set()
        await release.wait()
        usage.records = [{"date": _ago(minutes=1), "tokens": 9}]
        return usage.reply(request)

    api.reply = hang
    tick = asyncio.create_task(one.async_refresh())
    await arrived.wait()
    charts = hass.data[DATA_CHARTS]
    if change == "delete":
        await charts.async_delete_item("api_usage")
    else:
        await charts.async_update_item("api_usage", {"yaml": _yaml(name="New")})
    release.set()
    await tick
    assert await _state(hass) == (before if change == "edit" else None)
    assert await _rows(hass) == ([5] if change == "edit" else [])
    await one.async_refresh()
    assert len(api.seen) == 2


async def test_delete_removes_rows_and_sensor(hass, api, usage):  # noqa: F811
    await _start(hass, api)
    await hass.data[DATA_CHARTS].async_delete_item("api_usage")
    await _settle(hass)
    assert await _rows(hass) == []
    assert hass.states.get(ENTITY) is None
    assert er.async_get(hass).async_get(ENTITY) is None


@pytest.mark.parametrize("order", [("my_api", "second"), ("second", "my_api")])
async def test_move_keeps_one_sensor(hass, api, usage, order, caplog):  # noqa: F811
    entries = {name: _connection(hass, api.url, name) for name in order}
    assert await async_setup_component(hass, DOMAIN, {})
    await _create(hass)
    registry = er.async_get(hass)
    registry.async_update_entity(ENTITY, name="Mine")
    for target in ("second", "my_api"):
        await _edit(hass, connection=target)
        ours = [e for e in registry.entities.values() if e.platform == DOMAIN]
        assert [(e.entity_id, e.config_entry_id, e.name) for e in ours] == [
            (ENTITY, entries[target].entry_id, "Mine")
        ]
        assert hass.states.get(ENTITY).attributes["rows"] == 1
        assert "restored" not in hass.states.get(ENTITY).attributes
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_broken_charts_are_skipped(hass, api, usage, hass_storage, caplog):  # noqa: F811
    hass_storage["cronchart.charts"] = {
        "version": 1,
        "key": "cronchart.charts",
        "data": {
            "items": [
                {"id": "broken", "yaml": "a: ["},
                {"id": "bad_cron", "yaml": _yaml(name="Bad cron", cron="daily")},
                {"id": "api_usage", "yaml": _yaml()},
            ]
        },
    }
    entry = _connection(hass, api.url)
    assert await async_setup_component(hass, DOMAIN, {})
    await _settle(hass)
    assert list(entry.runtime_data) == ["api_usage"]
    assert await _rows(hass) == [5]
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 2
    assert errors[0].startswith("Chart broken skipped: bad YAML")
    assert errors[1] == (
        "Chart bad_cron skipped: invalid chart: 'cron' is not a cron expression"
    )


async def test_backup_holds_writes(hass, api, usage):  # noqa: F811
    entry = await _start(hass, api)
    before = await _state(hass)
    database = hass.data[DATA_DB]
    await backup.async_pre_backup(hass)
    usage.records.append({"date": _ago(minutes=1), "tokens": 9})
    tick = asyncio.create_task(entry.runtime_data["api_usage"].async_refresh())
    await asyncio.sleep(0.1)
    assert not tick.done()
    assert len(usage.since) == 1
    await backup.async_post_backup(hass)
    await tick
    assert (await _state(hass)).cursor != before.cursor
    assert not database.lock.locked()


async def test_post_backup_is_safe_without_pre(hass, api, usage, monkeypatch):  # noqa: F811
    await backup.async_pre_backup(hass)
    await backup.async_post_backup(hass)
    await _start(hass, api)
    database = hass.data[DATA_DB]
    await backup.async_post_backup(hass)
    monkeypatch.setattr(db, "HOLD_TIMEOUT", 0.01)
    async with database.lock:
        with pytest.raises(TimeoutError):
            await backup.async_pre_backup(hass)
        await backup.async_post_backup(hass)
        assert database.lock.locked()
    assert not database.lock.locked()
