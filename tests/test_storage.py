import asyncio
import json
import sqlite3
import threading

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    flush_store,
)

from custom_components.cronchart import chart, db, document
from custom_components.cronchart.const import DATA_CHARTS, DATA_DB, DOMAIN

SECRET = "s3cret-key-123"


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    pass


def _doc(**changes):
    return {
        "chart": "api_usage",
        "connection": "my_api",
        "path": "/usage",
        "cron": "*/15 * * * *",
        "select": "$.data[*]",
        "map": {"x": "date", "y": "tokens"},
        "card": {"graph_span": "30d"},
    } | changes


def _yaml(**changes):
    return json.dumps(_doc(**changes))


def _connection(hass, unique_id="my_api"):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=unique_id,
        unique_id=unique_id,
        data={
            "url": "http://h/v1",
            "headers": {"X-API-Key": SECRET},
            "params": {},
            "username": "",
            "password": "",
        },
    )
    entry.add_to_hass(hass)
    return entry


async def _setup(hass):
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()


@pytest.fixture
def reloads(hass, monkeypatch):
    seen = []
    monkeypatch.setattr(hass.config_entries, "async_schedule_reload", seen.append)
    return seen


@pytest.fixture
def send(hass, hass_ws_client):
    async def call(command, *, token=None, **data):
        client = await hass_ws_client(hass, *([token] if token else []))
        await client.send_json_auto_id({"type": f"cronchart/charts/{command}", **data})
        reply = await client.receive_json()
        await hass.async_block_till_done()
        return reply

    return call


@pytest.fixture
async def database(hass):
    database = await db.Database.async_open(hass)
    yield database
    await database.async_close()


async def _save(database, series=None, cursor=1, oldest=0, chart_id="c"):
    series = {"a": {10: "[1]", 20: "[2]"}} if series is None else series
    await database.async_save(chart_id, series, cursor, 100, {"v": "x"}, oldest)


@pytest.mark.parametrize("cursor", [42, "42", 1.5, "2026-12-22T00:00:00Z"])
async def test_cursor_keeps_its_type(database, cursor):
    assert await database.async_state("c") is None
    await _save(database, cursor=cursor)
    state = await database.async_state("c")
    assert state == (cursor, 100, {"v": "x"})
    assert type(state.cursor) is type(cursor)
    await _save(database, cursor=None)
    assert (await database.async_state("c")).cursor == cursor


async def test_upsert_prune_and_queries(database):
    await _save(database)
    await _save(database, {"a": {20: "[3]", 30: "[4]"}, "b": {30: "[5]"}}, oldest=20)
    assert await database.async_rows("c", "a", 0, 99) == [(20, "[3]"), (30, "[4]")]
    assert await database.async_rows("c", "a", 21, 30) == [(30, "[4]")]
    assert await database.async_series("c") == ["a", "b"]
    assert await database.async_count("c") == 3
    await database.async_reset_cursor("c")
    assert await database.async_state("c") == (None, None, {"v": "x"})
    assert await database.async_count("c") == 3


async def test_delete_is_per_chart(database):
    await _save(database)
    await _save(database, chart_id="other")
    await database.async_delete("c")
    assert await database.async_count("c") == 0
    assert await database.async_state("c") is None
    assert await database.async_count("other") == 2


async def test_failed_save_changes_nothing(database):
    await _save(database)
    # the prune is the last statement, so rows and cursor are already written
    with pytest.raises(sqlite3.Error):
        await _save(database, {"a": {10: "[9]", 99: "[9]"}}, cursor=2, oldest=object())
    assert await database.async_rows("c", "a", 0, 99) == [(10, "[1]"), (20, "[2]")]
    assert (await database.async_state("c")).cursor == 1


async def test_cancelled_caller_keeps_the_lock(database):
    started, release = threading.Event(), threading.Event()

    def slow():
        started.set()
        release.wait(5)

    task = asyncio.create_task(database._run(slow))
    while not started.is_set():
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert database.lock.locked()
    release.set()
    await _save(database)
    assert await database.async_count("c") == 2


async def test_corrupt_file_is_kept(hass):
    with open(hass.config.path(db.FILE), "wb") as file:
        file.write(b"not a database" * 100)
    with pytest.raises(HomeAssistantError, match="left as it is"):
        await db.Database.async_open(hass)
    with open(hass.config.path(db.FILE), "rb") as file:
        assert file.read() == b"not a database" * 100


@pytest.mark.parametrize(
    ("changes", "reset"),
    [
        ({"connection": "other"}, True),
        ({"method": "POST"}, True),
        ({"path": "/x"}, True),
        ({"params": {"a": 1}}, True),
        ({"payload": "x"}, True),
        ({"headers": {"a": "b"}}, True),
        ({"cursor": {"select": "$.a"}}, True),
        ({"select": "$.x[*]"}, True),
        ({"jq": "."}, True),
        ({"map": {"x": "date", "y": "other"}}, True),
        ({"card": {"graph_span": "31d"}}, True),
        ({"keep": "90d"}, True),
        ({"card": {"graph_span": "7d"}}, False),
        ({"card": {"graph_span": "30d", "yaxis": []}}, False),
        ({"keep": "1d"}, False),
        ({"chart": "other"}, False),
        ({"cron": "0 * * * *"}, False),
        ({"variables": {"a": "$.a"}}, False),
        ({"timeout": 20}, False),
    ],
)
def test_needs_reset(changes, reset):
    assert chart.needs_reset(_doc(), _doc(**changes)) is reset


def test_snapshot_needs_reset_for_new_variables():
    old = _doc()
    del old["map"]
    assert not chart.needs_reset(old, old)
    assert chart.needs_reset(old, old | {"variables": {"a": "$.a"}})
    assert chart.needs_reset(old, old | {"requests": {"a": {}}})


async def test_crud(hass, send, hass_storage, reloads):
    entry = _connection(hass)
    await _setup(hass)
    text = "# kept as written\n" + _yaml()
    reply = await send("create", yaml=text)
    assert reply["result"] == {"id": "api_usage"}
    assert reloads == [entry.entry_id]
    assert (await send("list"))["result"] == [{"id": "api_usage", "yaml": text}]

    edited = _yaml(card={"graph_span": "7d"})
    reply = await send("update", chart_id="api_usage", yaml=edited)
    assert reply["result"] == {"id": "api_usage"}
    assert reloads == [entry.entry_id] * 2

    await flush_store(hass.data[DATA_CHARTS].store)
    assert hass_storage["cronchart.charts"]["data"]["items"] == [
        {"id": "api_usage", "yaml": edited}
    ]

    assert (await send("delete", chart_id="api_usage"))["success"]
    assert reloads == [entry.entry_id] * 3
    assert (await send("list"))["result"] == []
    reply = await send("update", chart_id="api_usage", yaml=edited)
    assert reply["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    ("command", "data"),
    [
        ("list", {}),
        ("subscribe", {}),
        ("create", {"yaml": "x"}),
        ("update", {"chart_id": "api_usage", "yaml": "x"}),
        ("delete", {"chart_id": "api_usage"}),
    ],
)
async def test_admin_only(hass, send, hass_read_only_access_token, command, data):
    _connection(hass)
    await _setup(hass)
    await send("create", yaml=_yaml())
    reply = await send(command, token=hass_read_only_access_token, **data)
    assert reply["error"]["code"] == "unauthorized"
    assert [c["yaml"] for c in (await send("list"))["result"]] == [_yaml()]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: [", "bad YAML"),
        (_yaml(surprise=1), "surprise"),
        (_yaml(connection="nope"), "unknown connection"),
        (_yaml(path="../x"), "path"),
        (_yaml(cursor={"select": "$.x", "align": "week"}), "align"),
        (_yaml(keep="7 bananas"), "duration"),
        (_yaml(keep="0d"), "above 0"),
        (_yaml(cursor={"select": "$.a", "lag": "soon"}), "duration"),
        (_yaml(cursor={"select": "$["}), "bad JSONPath"),
        (_yaml(select="$["), "bad JSONPath"),
        (_yaml(variables={"a": "$["}), "bad JSONPath"),
        (_yaml(jq=".["), "jq syntax error"),
        (_yaml(cron="61 * * * *"), "cron"),
        (_yaml(cron="daily"), "cron"),
        (_yaml(card={"range_selector": {}}), "set 'keep'"),
        (_yaml(card={"all_series_config": {"transform": "x"}}), "transform"),
        (_yaml(card={"variables": 1}), "invalid card"),
        (_yaml(select=f"$[?{SECRET}"), "bad JSONPath"),
    ],
)
async def test_invalid_is_not_saved(hass, send, reloads, text, message):
    _connection(hass)
    await _setup(hass)
    reply = await send("create", yaml=text)
    assert reply["error"]["code"] == "invalid_format", reply
    assert message in reply["error"]["message"]
    assert SECRET not in reply["error"]["message"]
    assert (await send("list"))["result"] == []

    await send("create", yaml=_yaml())
    reloads.clear()
    reply = await send("update", chart_id="api_usage", yaml=text)
    assert message in reply["error"]["message"]
    assert (await send("list"))["result"][0]["yaml"] == _yaml()
    assert not reloads


async def test_jq_that_fails_on_no_records_is_saved(hass, send):
    _connection(hass)
    await _setup(hass)
    assert (await send("create", yaml=_yaml(jq=".[0].a | split(\",\")")))["success"]


async def test_name_collision(hass, send):
    _connection(hass)
    await _setup(hass)
    await send("create", yaml=_yaml())
    reply = await send("create", yaml=_yaml())
    assert "already exists" in reply["error"]["message"]
    await send("create", yaml=_yaml(chart="second"))
    reply = await send("update", chart_id="second", yaml=_yaml())
    assert "must stay 'second'" in reply["error"]["message"]
    assert [c["id"] for c in (await send("list"))["result"]] == ["api_usage", "second"]


async def test_connection_defaults_to_the_chart_name(hass, send):
    _connection(hass, "api_usage")
    await _setup(hass)
    doc = _doc()
    del doc["connection"]
    text = json.dumps(doc)
    assert document.parse(text)["connection"] == "api_usage"
    assert (await send("create", yaml=text))["success"]


async def test_old_name_key_still_works(hass, send):
    _connection(hass)
    await _setup(hass)
    await send("create", yaml=_yaml())
    doc = _doc()
    del doc["chart"]
    old = json.dumps(doc | {"name": "API usage"})
    assert document.parse(old) == document.parse(_yaml())
    assert (await send("update", chart_id="api_usage", yaml=old))["success"]
    assert '"chart": "api_usage"' in hass.data[DATA_CHARTS].data["api_usage"]["yaml"]


async def test_stored_old_formats_are_converted(hass, send, hass_storage, reloads):
    text = """name: API usage  # mine
connection: my_api
resource: /usage
cron: 0 * * * *
card: {}
"""
    items = [{"id": "api_usage", "yaml": text}]
    hass_storage["cronchart.charts"] = {
        "version": 1, "key": "cronchart.charts", "data": {"items": items},
    }
    _connection(hass)
    await _setup(hass)
    new = text.replace("name: API usage", 'chart: "api_usage"').replace("resource", "path")
    assert (await send("list"))["result"] == [{"id": "api_usage", "yaml": new}]
    assert hass_storage["cronchart.charts"]["data"]["items"] == items


async def test_concurrent_creates_make_one_chart(hass):
    _connection(hass)
    await _setup(hass)
    charts = hass.data[DATA_CHARTS]
    text = _yaml(jq=".")
    results = await asyncio.gather(
        *(charts.async_create_item({"yaml": text}) for _ in range(2)),
        return_exceptions=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert list(charts.data) == ["api_usage"]
    assert any(isinstance(r, ValueError) for r in results)


async def test_edit_and_delete_rows(hass, send, reloads):
    _connection(hass)
    await _setup(hass)
    database = hass.data[DATA_DB]
    await send("create", yaml=_yaml())
    await _save(database, chart_id="api_usage", cursor=5)

    await send("update", chart_id="api_usage", yaml=_yaml(cron="0 * * * *"))
    assert (await database.async_state("api_usage")).cursor == 5

    await send("update", chart_id="api_usage", yaml=_yaml(path="/other"))
    assert (await database.async_state("api_usage")).cursor is None
    assert await database.async_count("api_usage") == 2

    await send("delete", chart_id="api_usage")
    assert await database.async_count("api_usage") == 0
    assert await database.async_state("api_usage") is None


async def test_changed_connection_reloads_both(hass, send, reloads):
    first, second = _connection(hass), _connection(hass, "second")
    await _setup(hass)
    await send("create", yaml=_yaml())
    reloads.clear()
    await send("update", chart_id="api_usage", yaml=_yaml(connection="second"))
    assert sorted(reloads) == sorted([first.entry_id, second.entry_id])


async def test_entry_is_really_reloaded(hass, send, monkeypatch):
    entry = _connection(hass)
    await _setup(hass)
    loads = []
    real = hass.config_entries.async_reload

    async def reload(entry_id):
        loads.append(entry_id)
        return await real(entry_id)

    monkeypatch.setattr(hass.config_entries, "async_reload", reload)
    await send("create", yaml=_yaml())
    assert loads == [entry.entry_id]


async def test_charts_load_and_outlive_their_connection(
    hass, send, hass_storage, reloads
):
    hass_storage["cronchart.charts"] = {
        "version": 1,
        "key": "cronchart.charts",
        "data": {
            "items": [
                {"id": "orphan", "yaml": _yaml(chart="orphan", connection="gone")},
                {"id": "broken", "yaml": "a: ["},
            ]
        },
    }
    entry = _connection(hass)
    await _setup(hass)
    assert not reloads
    assert [c["id"] for c in (await send("list"))["result"]] == ["orphan", "broken"]

    await send("create", yaml=_yaml())
    edited = _yaml(chart="orphan", connection="gone", cron="0 * * * *")
    assert (await send("update", chart_id="orphan", yaml=edited))["success"]
    assert (await send("update", chart_id="broken", yaml=_yaml(chart="broken")))[
        "success"
    ]

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert len((await send("list"))["result"]) == 3
    reply = await send("create", yaml=_yaml(chart="new"))
    assert "unknown connection" in reply["error"]["message"]
    for chart_id in ("orphan", "broken", "api_usage"):
        assert (await send("delete", chart_id=chart_id))["success"]


def test_stored_document_that_no_longer_parses():
    assert document._stored({"yaml": "a: ["}) is None
