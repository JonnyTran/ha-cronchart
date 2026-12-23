"""Several requests per chart, and charts that are a snapshot without dates."""

import json

import pytest
from aiohttp import web
from homeassistant.setup import async_setup_component

from custom_components.cronchart import document
from custom_components.cronchart.const import DATA_CHARTS, DATA_DB, DOMAIN

from test_card import send  # noqa: F401
from test_schedule import SECRET, YEARLY, _connection, _enable, _settle, _tick  # noqa: F401

DOC = {
    "chart": "api_usage",
    "connection": "my_api",
    "cron": YEARLY,
    "requests": {
        "spending": {"path": "/spending"},
        "budget": {"path": "/budget", "params": {"per_page": 100}},
    },
    "jq": """
      (.budget.items | map({(.id): .amount}) | add) as $budget
      | .spending.items | map({name, spent, budget: $budget[.id]})
    """,
    "variables": {"total": "$.spending.total"},
    "card": {"series": [{"name": "spent", "data_generator": "return rows.map(r => [r.name, r.spent]);"}]},
}
RECORDS = [{"name": "Food", "spent": 5, "budget": 9}, {"name": "Fun", "spent": 2, "budget": None}]


@pytest.fixture
def shop(api):
    replies = {
        "/v1/spending": {
            "total": 7,
            "items": [{"id": "a", "name": "Food", "spent": 5}, {"id": "b", "name": "Fun", "spent": 2}],
        },
        "/v1/budget": {"items": [{"id": "a", "amount": 9}]},
    }

    def reply(request):
        found = replies[request.path]
        return found if isinstance(found, web.Response) else web.json_response(found)

    api.reply = reply
    return replies


async def _start(hass, api, doc=DOC):
    entry = _connection(hass, api.url)
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.data[DATA_CHARTS].async_create_item({"yaml": json.dumps(doc)})
    await _settle(hass)
    return entry


async def test_joined_snapshot(hass, api, shop, send):  # noqa: F811
    await _start(hass, api)
    assert [r.path for r, _ in api.seen] == ["/v1/spending", "/v1/budget"]
    assert api.seen[1][0].query == {"per_page": "100"}
    card = (await send("card", chart="api_usage"))["result"]["card"]
    assert card["variables"] == {"total": 7, "records": RECORDS}
    assert card["series"][0]["data_generator"] == (
        "const rows = variables.records; return rows.map(r => [r.name, r.spent]);"
    )


async def test_a_failed_request_keeps_the_old_data(hass, api, shop):
    entry = await _start(hass, api)
    before = await hass.data[DATA_DB].async_state("api_usage")
    revision = hass.states.get("sensor.cronchart_api_usage").attributes["revision"]
    shop["/v1/spending"]["total"] = 8
    shop["/v1/budget"] = web.Response(status=500)
    await _tick(hass, entry)
    assert await hass.data[DATA_DB].async_state("api_usage") == before
    shop["/v1/budget"] = {"items": []}
    await _tick(hass, entry)
    assert (await hass.data[DATA_DB].async_state("api_usage")).variables["total"] == 8
    after = hass.states.get("sensor.cronchart_api_usage").attributes["revision"]
    assert after != revision


async def test_new_records_change_the_revision(hass, api, shop):
    entry = await _start(hass, api, DOC | {"variables": {}})
    revision = hass.states.get("sensor.cronchart_api_usage").attributes["revision"]
    shop["/v1/budget"]["items"][0]["amount"] = 10
    await _tick(hass, entry)
    after = hass.states.get("sensor.cronchart_api_usage").attributes["revision"]
    assert after != revision


async def test_history_becomes_a_snapshot(hass, api, shop):
    doc = {k: v for k, v in DOC.items() if k not in ("requests", "jq", "variables")}
    doc |= {"path": "/spending", "select": "$.items[*]"}
    await _start(hass, api, doc | {"jq": "map(. + {t: now})", "map": {"x": "t", "y": "spent"}})
    assert await hass.data[DATA_DB].async_count("api_usage") == 1
    await hass.data[DATA_CHARTS].async_update_item("api_usage", {"yaml": json.dumps(doc)})
    await _settle(hass)
    state = await hass.data[DATA_DB].async_state("api_usage")
    assert [r["name"] for r in state.variables["records"]] == ["Food", "Fun"]


@pytest.mark.parametrize(
    ("select", "records"),
    [("$.items[*].spent", [5, 2]), (None, "whole")],
)
async def test_without_jq(hass, api, shop, select, records):
    doc = {k: v for k, v in DOC.items() if k not in ("requests", "jq")}
    doc |= {"path": "/spending", "variables": {}}
    await _start(hass, api, doc | ({"select": select} if select else {}))
    state = await hass.data[DATA_DB].async_state("api_usage")
    whole = [shop["/v1/spending"]]
    assert state.variables["records"] == (whole if records == "whole" else records)


async def test_one_cursor_for_all_requests(hass, api, shop):
    shop["/v1/spending"]["at"] = "2026-01-01T00:00:00Z"
    since = {"params": {"since": "{{ cursor }}"}}
    doc = DOC | {
        "requests": {k: v | since for k, v in DOC["requests"].items()},
        "cursor": {"select": "$.spending.at", "format": "raw", "initial_value": "first"},
    }
    entry = await _start(hass, api, doc)
    await _tick(hass, entry)
    assert [r.query["since"] for r, _ in api.seen] == ["first"] * 2 + ["2026-01-01T00:00:00Z"] * 2


async def test_another_service_gets_no_credentials(hass, api, shop, hass_ws_client):
    entry = _connection(hass, api.url)
    login = {"params": {"key": SECRET}, "username": "someone", "password": "pass-word"}
    hass.config_entries.async_update_entry(entry, data={**entry.data, **login})
    assert await async_setup_component(hass, DOMAIN, {})
    client = await hass_ws_client(hass)
    other = {"path": f"{api.url}/budget", "params": {"a": 1}, "headers": {"X-Own": "b"}}
    doc = DOC | {"requests": DOC["requests"] | {"budget": other}}

    async def preview():
        await client.send_json_auto_id({"type": "cronchart/preview", "yaml": json.dumps(doc)})
        return await client.receive_json()

    result = (await preview())["result"]
    first, second = (request for request, _ in api.seen)
    assert first.headers["X-API-Key"] == first.query["key"] == SECRET
    assert "Authorization" in first.headers
    assert second.query == {"a": "1"}
    assert second.headers["X-Own"] == "b"
    assert not {"X-API-Key", "Authorization"} & set(second.headers)
    assert result["requests"]["budget"]["headers"] == {"X-Own": "b"}
    assert result["requests"]["budget"]["params"] == {"a": 1}

    shop["/v1/budget"] = web.Response(status=401)
    assert (await preview())["error"]["message"] == f"HTTP 401 from {api.url}/budget"
    await hass.async_block_till_done()
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_preview(hass, api, shop, hass_ws_client):
    shop["/v1/spending"]["items"][0]["name"] = "Food " + "x" * 5000
    shop["/v1/spending"]["echo"] = SECRET
    _connection(hass, api.url)
    assert await async_setup_component(hass, DOMAIN, {})
    client = await hass_ws_client(hass)

    async def send(command, **data):
        await client.send_json_auto_id({"type": f"cronchart/{command}", **data})
        return await client.receive_json()

    short = (await send("preview", yaml=json.dumps(DOC)))["result"]
    assert set(short["requests"]) == {"spending", "budget"}
    assert short["requests"]["budget"]["params"] == {"per_page": 100}
    assert "request" not in short and "response" not in short
    assert short["variables"] == {"total": 7}
    assert short["records"]["first"][1] == RECORDS[1]
    full = (await send("preview", yaml=json.dumps(DOC), full=True))["result"]
    assert full.keys() - short.keys() == {"response"}
    assert full["response"]["budget"] == shop["/v1/budget"]
    assert SECRET not in json.dumps([short, full])


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"path": "/x"}, "path"),
        ({"timeout": 5}, "timeout"),
        ({"requests": {}}, "requests"),
        ({"requests": {"bad-name": {"path": "/x"}}}, "bad-name"),
        ({"requests": {"a": {"path": "/x", "payload": "x"}}}, "method: POST"),
        ({"requests": {"a": {"path": "/x", "headers": {"Host": "x"}}}}, "Host"),
        ({"variables": {"records": "$.a"}}, "variables.records"),
    ],
)
def test_invalid(changes, message):
    with pytest.raises(ValueError, match=message):
        document.parse(json.dumps(DOC | changes))


def test_every_path_is_checked():
    doc = document.parse(json.dumps(DOC | {"requests": {"a": {"path": "/x"}, "b": {"path": "/../x"}}}))
    with pytest.raises(Exception, match="must be below"):
        document.check(doc, "https://example.com/v1")
