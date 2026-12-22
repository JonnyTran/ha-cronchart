import json
from pathlib import Path

import pytest
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.cronchart import db, fetch
from custom_components.cronchart.const import DATA_CHARTS, DATA_DB, DOMAIN

from test_schedule import ENTITY, SECRET, _ago, _edit, _settle, _start, usage  # noqa: F401


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations, socket_enabled):
    pass


@pytest.fixture
async def send(hass, hass_ws_client, hass_read_only_access_token):
    client = None

    async def call(command, **data):
        nonlocal client
        client = client or await hass_ws_client(hass, hass_read_only_access_token)
        await client.send_json_auto_id({"type": f"cronchart/{command}", **data})
        return await client.receive_json()

    return call


async def _card(send, chart="api_usage"):
    reply = await send("card", chart=chart)
    assert reply["success"], reply
    return reply["result"]


async def _rows(send, series="tokens", **msg):
    msg = {"chart": "api_usage", "start": 0, "end": 2**52} | msg
    reply = await send("rows", series=series, **msg)
    assert reply["success"], reply
    return reply["result"]


async def test_card_and_rows_for_a_read_only_user(hass, api, usage, send):
    await _start(hass, api)
    got = await _card(send)
    assert got["entity"] == ENTITY
    assert got["revision"] == hass.states.get(ENTITY).attributes["revision"]
    card = got["card"]
    assert card["type"] == "custom:apexcharts-card"
    assert card["variables"] == {"currency": "USD"}
    assert card["series"][0]["name"] == "tokens"
    assert '"series": "tokens"' in card["series"][0]["data_generator"]
    ((ts, value),) = await _rows(send)
    assert value == 5
    assert await _rows(send, start=ts + 1) == []
    assert await _rows(send, end=ts - 1) == []
    assert await _rows(send, series="nope") == []
    assert await _rows(send, series=None) == []
    for command in ("preview", "charts/list"):
        reply = await send(command, **({"yaml": ""} if command == "preview" else {}))
        assert reply["error"]["code"] == "unauthorized"


async def test_renamed_entity(hass, api, usage, send):
    await _start(hass, api)
    er.async_get(hass).async_update_entity(ENTITY, new_entity_id="sensor.mine")
    await _settle(hass)
    got = await _card(send)
    assert got["entity"] == got["card"]["series"][0]["entity"] == "sensor.mine"


async def test_unloaded_connection_still_draws(hass, api, usage, send):
    entry = await _start(hass, api)
    before = await _card(send)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _settle(hass)
    assert "revision" not in hass.states.get(ENTITY).attributes
    assert await _card(send) == before
    assert len(await _rows(send)) == 1


async def test_template_edit_changes_the_revision(hass, api, usage, send):
    await _start(hass, api)
    before = await _card(send)
    await _edit(hass, card={"graph_span": "30d", "header": {"title": "new"}})
    after = await _card(send)
    assert after["card"]["header"] == {"title": "new"}
    assert after["revision"] != before["revision"]
    assert after["revision"] == hass.states.get(ENTITY).attributes["revision"]


async def test_errors(hass, api, usage, send):
    entry = await _start(hass, api)
    reply = await send("card", chart="nope")
    assert "unknown chart 'nope'" in reply["error"]["message"]

    item = hass.data[DATA_CHARTS].data["api_usage"]
    text = item["yaml"]
    item["yaml"] = "name: ["
    assert "bad YAML" in (await send("card", chart="api_usage"))["error"]["message"]
    item["yaml"] = text

    await hass.config_entries.async_remove(entry.entry_id)
    await _settle(hass)
    for command, data in (("card", {}), ("rows", {"series": "tokens", "start": 0, "end": 1})):
        reply = await send(command, chart="api_usage", **data)
        assert "'my_api' was removed" in reply["error"]["message"]


async def test_non_finite_values_are_null(hass, api, usage, send):
    usage.records = [{"date": _ago(hours=2), "tokens": float("nan"), "n": float("inf")}]
    await _start(hass, api, map={"x": "date", "y": {"v": ["tokens", "n"]}})
    ((_, value),) = await _rows(send, series="v")
    assert value == [None, None]


async def test_secrets_are_scrubbed_and_rows_still_found(hass, api, usage, send):
    usage.meta = {"currency": SECRET}
    usage.records = [
        {"date": _ago(hours=3), "tokens": 1, "model": f"a {SECRET}", "note": SECRET},
        {"date": _ago(hours=2), "tokens": 2, "model": "a **REDACTED**", "note": "ok"},
    ]
    await _start(
        hass,
        api,
        map={"x": "date", "y": "tokens", "split_by": "model", "label": "note"},
        card={"graph_span": "30d", "header": {"title": SECRET}},
    )
    got = await _card(send)
    assert SECRET not in json.dumps(got)
    names = [s["name"] for s in got["card"]["series"]]
    assert len(set(names)) == 2
    rows = [await _rows(send, series=name) for name in names]
    assert SECRET not in json.dumps(rows)
    assert sorted(r[0][1] for r in rows) == [1, 2]
    assert fetch.REDACTED in json.dumps(rows)


async def test_secret_in_generated_code_is_left_alone(hass, api, usage, send):
    entry = await _start(hass, api)
    hass.config_entries.async_update_entry(
        entry, data=entry.data | {"username": "hass", "password": "rows"}
    )
    generator = (await _card(send))["card"]["series"][0]["data_generator"]
    assert generator.startswith('const rows = await hass.callWS({...{"type": "cronchart/rows"')


async def test_card_is_served_and_loaded(hass, hass_client_no_auth):
    assert await async_setup_component(hass, DOMAIN, {})
    (url,) = [u for u in hass.data[DATA_EXTRA_MODULE_URL] if "cronchart" in u]
    assert url.startswith("/cronchart/cronchart-card.js?v=")
    client = await hass_client_no_auth()
    response = await client.get(url)
    assert response.status == 200
    assert "javascript" in response.headers["Content-Type"]
    assert "customElements.define(\"cronchart-card\"" in await response.text()
