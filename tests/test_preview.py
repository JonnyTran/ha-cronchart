import asyncio
import base64
import gzip
import json
import logging
import threading
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, quote_plus

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cronchart import SHOWN_CHARS, chart, fetch
from custom_components.cronchart.const import DOMAIN

HEADER = 'hdr key/+="x\\ü'
PARAM = "par am&=/?%"
USER = "user-name"
PASSWORD = "p@ss word/+"
BASIC = base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
TOKEN = "tok-123456"


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations, socket_enabled):
    pass


def _ago(hours):
    return (datetime.now(UTC) - timedelta(hours=hours)).isoformat()


def _usage(request):
    return web.json_response(
        {
            "data": [
                {"date": _ago(2), "tokens": 5, "model": "a"},
                {"date": _ago(1), "tokens": 7, "model": "b"},
                {"date": _ago(999), "tokens": 1, "model": "a"},
            ],
            "meta": {"currency": "USD"},
        }
    )


class Api:
    def __init__(self):
        self.seen = []
        self.reply = _usage

    async def handle(self, request):
        self.seen.append((request, await request.read()))
        result = self.reply(request)
        return await result if asyncio.iscoroutine(result) else result


@pytest.fixture
async def api(socket_enabled):
    api = Api()
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", api.handle)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    api.url = str(server.make_url("/v1"))
    yield api
    await server.close()


async def _connect(hass, url, *, load=True, **data):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="My API",
        unique_id="my_api",
        data={"url": url, "headers": {}, "params": {}, "username": "", "password": ""}
        | data,
    )
    entry.add_to_hass(hass)
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    if not load:
        assert await hass.config_entries.async_unload(entry.entry_id)
    return entry


@pytest.fixture
def preview(hass, hass_ws_client):
    async def call(text=None, *, token=None, **changes):
        if text is None:
            doc = {
                "name": "API usage",
                "connection": "my_api",
                "resource": "/usage",
                "cron": "*/15 * * * *",
                "select": "$.data[*]",
                "map": {"x": "date", "y": "tokens", "split_by": "model"},
                "card": {"graph_span": "30d"},
            }
            text = json.dumps(doc | changes)
        client = await hass_ws_client(hass, *([token] if token else []))
        await client.send_json_auto_id({"type": "cronchart/preview", "yaml": text})
        return await client.receive_json()

    return call


async def _ok(preview, **changes):
    reply = await preview(**changes)
    assert reply["success"], reply
    return reply["result"]


async def _error(preview, text=None, **changes):
    reply = await preview(text, **changes)
    assert not reply["success"], reply
    assert reply["error"]["code"] == "home_assistant_error", reply
    return reply["error"]["message"]


async def test_get(hass, api, preview):
    await _connect(hass, api.url)
    result = await _ok(
        preview,
        params={"since": "{{ cursor }}", "range": ["{{now}}"]},
        cursor={"select": "$.data[*].date"},
        variables={"currency": "$.meta.currency"},
    )
    request = api.seen[0][0]
    assert request.path == "/v1/usage"
    assert request.query["since"] == result["cursor"]["sent"]
    assert request.query["range"].endswith("Z")
    assert result["request"]["url"] == f"{api.url}/usage"
    assert result["chart_id"] == "api_usage"
    assert result["records"]["total"] == 3
    assert result["points"]["total"] == 2
    assert result["points"]["dropped_older_than_keep"] == 1
    assert [p[1] for p in result["points"]["series"]["a"]["latest"]] == [5]
    assert result["cursor"]["next"] == result["records"]["first"][1]["date"]
    assert result["keep"] == 30 * 86400
    assert result["variables"] == {"currency": "USD"}
    assert result["card"]["variables"] == {"currency": "USD"}
    assert [s["name"] for s in result["card"]["series"]] == ["a", "b"]


@pytest.mark.parametrize(
    ("payload", "content_type", "sent"),
    [
        ({"q": [{"from": "{{ cursor }}"}]}, "application/json", {"q": [{"from": 42}]}),
        ("from={{cursor}}", "text/plain", "from=42"),
    ],
)
async def test_post(hass, api, preview, payload, content_type, sent):
    await _connect(hass, api.url)
    result = await _ok(
        preview,
        method="POST",
        payload=payload,
        cursor={"select": "$.data[*].model", "format": "raw", "initial_value": 42},
    )
    request, body = api.seen[0]
    assert request.method == "POST"
    assert request.content_type == content_type
    assert (json.loads(body) if isinstance(payload, dict) else body.decode()) == sent
    assert result["cursor"] == {"sent": 42, "next": "a"}


async def test_admin_only(hass, api, preview, hass_read_only_access_token):
    await _connect(hass, api.url)
    reply = await preview(token=hass_read_only_access_token)
    assert reply["error"]["code"] == "unauthorized"
    assert not api.seen


@pytest.mark.parametrize(
    "tag",
    ["!secret a", "!include /etc/passwd", "!env_var HOME", "!!python/name:os.system"],
)
async def test_yaml_tags_refused(hass, api, preview, tag):
    await _connect(hass, api.url)
    assert "bad YAML" in await _error(preview, f"name: {tag}")


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"surprise": 1}, "surprise"),
        ({"select": None}, "select"),
        ({"map": {"y": "tokens"}}, "map"),
        ({"params": {"a": True}}, "params"),
        ({"timeout": 0}, "timeout"),
        ({"method": "DELETE"}, "method"),
        ({"payload": "x"}, "POST"),
        ({"headers": {"host": "evil"}}, "Host"),
        ({"name": "!!!"}, "name"),
        ({"cursor": {"select": "$", "format": "raw"}}, "initial_value"),
        ({"connection": "nope"}, "unknown connection"),
        ({"card": {"series": "x"}}, "invalid card"),
        ({"card": {"range_selector": {}}}, "set 'keep'"),
        ({"select": "$["}, "bad JSONPath"),
        ({"cron": "daily"}, "cron"),
    ],
)
async def test_invalid_document(hass, api, preview, changes, message):
    await _connect(hass, api.url)
    assert message in await _error(preview, **changes)


async def test_not_a_mapping_and_syntax(hass, api, preview):
    await _connect(hass, api.url)
    assert "invalid chart" in await _error(preview, "just text")
    assert "bad YAML at line" in await _error(preview, "a: [")


async def test_infinite_timeout_refused(hass, api, preview):
    await _connect(hass, api.url)
    assert "seconds above 0" in await _error(preview, "timeout: .inf")


async def test_unloaded_connection(hass, api, preview):
    await _connect(hass, api.url, load=False)
    assert "not loaded" in await _error(preview)


@pytest.mark.parametrize(
    "resource",
    [
        "https://evil.example/x",
        "HTTP:evil",
        "//evil.example/x",
        "%2F%2Fevil.example/x",
        "\\\\evil.example",
        "a\\b",
        "a%5cb",
        "a?b=1",
        "a#b",
        "../x",
        "a/../../x",
        "%2e%2e/x",
        "%252e%252e/x",
        "a%2f..%2fx",
        "..;/x",
        "a/./b",
    ],
)
async def test_resource_refused(hass, api, preview, resource):
    await _connect(hass, api.url)
    assert "resource" in await _error(preview, resource=resource)
    assert not api.seen


@pytest.mark.parametrize(
    ("base", "resource", "url"),
    [
        ("https://h/v1", "/usage", "https://h/v1/usage"),
        ("https://h/v1/", "usage", "https://h/v1/usage"),
        ("https://h", "/a:b/c", "https://h/a:b/c"),
        ("https://h:8443/v1", "@evil.example", "https://h:8443/v1/@evil.example"),
    ],
)
def test_build_url(base, resource, url):
    assert str(fetch.build_url(base, resource)) == url


async def test_connection_wins(hass, api, preview):
    await _connect(
        hass,
        api.url,
        headers={"X-Api-Key": "conn-key"},
        params={"key": "conn-param"},
        username=USER,
        password=PASSWORD,
    )
    await _ok(
        preview,
        headers={"x-api-key": "chart", "authorization": "chart", "X-Other": 1},
        params={"key": "chart", "other": 2},
    )
    request = api.seen[0][0]
    assert request.headers.getall("X-Api-Key") == ["conn-key"]
    assert request.headers.getall("Authorization") == [f"Basic {BASIC}"]
    assert request.headers["X-Other"] == "1"
    assert request.query.getall("key") == ["conn-param"]
    assert request.query["other"] == "2"


async def test_redirect(hass, api, preview):
    await _connect(hass, api.url, params={"api_key": PARAM})
    api.reply = lambda request: web.Response(
        status=302, headers={"Location": f"http://evil.example/?k={quote_plus(PARAM)}"}
    )
    message = await _error(preview)
    assert "302" in message
    assert f"http://evil.example/?k={fetch.REDACTED}" in message
    assert len(api.seen) == 1


async def test_401_starts_reauth(hass, api, preview):
    entry = await _connect(hass, api.url)
    api.reply = lambda request: web.Response(status=401)
    assert "401" in await _error(preview)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["entry_id"] for f in flows] == [entry.entry_id]


@pytest.mark.parametrize(
    ("status", "headers", "text"),
    [
        (429, {"Retry-After": "30"}, "Retry-After: 30"),
        (500, {}, "HTTP 500 from /v1/usage"),
    ],
)
async def test_http_errors_hide_the_body(hass, api, preview, status, headers, text):
    await _connect(hass, api.url)
    api.reply = lambda request: web.Response(
        status=status, headers=headers, text="body-text"
    )
    message = await _error(preview)
    assert text in message
    assert "body-text" not in message


async def test_timeout_and_refused_connection(hass, api, preview):
    entry = await _connect(hass, api.url, params={"api_key": PARAM})

    async def slow(request):
        await asyncio.sleep(1)
        return web.json_response({})

    api.reply = slow
    assert "timed out after 0.1 s" in await _error(preview, timeout=0.1)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "url": "http://127.0.0.1:1"}
    )
    message = await _error(preview)
    assert message == "request to /usage failed: ClientConnectorError"


@pytest.mark.parametrize("compressed", [False, True])
async def test_oversized_response(hass, api, preview, compressed):
    await _connect(hass, api.url)
    body = b" " * (fetch.MAX_BYTES + 1)
    headers = {}
    if compressed:
        body = gzip.compress(body)
        headers = {"Content-Encoding": "gzip"}
        assert len(body) < fetch.MAX_BYTES
    api.reply = lambda request: web.Response(body=body, headers=headers)
    assert "over 10 MB" in await _error(preview)


async def test_not_json_and_non_finite_numbers(hass, api, preview):
    await _connect(hass, api.url)
    api.reply = lambda request: web.Response(text="<html>body-text")
    assert await _error(preview) == "response from /v1/usage is not JSON"
    record = (
        f'{{"date": "{_ago(1)}", "tokens": NaN, "n": -Infinity, "big": 1e999, '
        f'"huge": {10**23}, "s": {json.dumps(chr(0xD800))}}}'
    )
    api.reply = lambda request: web.Response(
        text=f'{{"data": [{record}], "v": Infinity}}'
    )
    result = await _ok(
        preview, map={"x": "date", "y": "tokens"}, variables={"v": "$.v"}
    )
    first = result["records"]["first"][0]
    assert (first["n"], first["big"], first["huge"]) == (None, None, str(10**23))
    assert result["variables"] == {"v": None}
    assert result["points"]["series"]["tokens"]["latest"][0][1] is None


@pytest.mark.parametrize(
    ("data", "changes", "message"),
    [
        ([{"date": "2026-01-01"}], {}, "record 1 has no key 'model'"),
        (
            [{"date": "body-text", "model": "a", "tokens": 1}],
            {},
            "'date' is not a date",
        ),
        ([[1, 2]], {}, "record 1 is not an object"),
        (
            [],
            {"cursor": {"select": "$.other"}, "select": "$.data"},
            "record 1 is not an object",
        ),
        (
            [{"x": "body-text"}],
            {"cursor": {"select": "$.data[*].x"}, "select": "$.none"},
            "cursor.select",
        ),
    ],
)
async def test_data_errors(hass, api, preview, data, changes, message):
    await _connect(hass, api.url)
    api.reply = lambda request: web.json_response({"data": data})
    error = await _error(preview, **changes)
    assert message in error
    assert "body-text" not in error


async def test_empty_result(hass, api, preview):
    await _connect(hass, api.url)
    result = await _ok(preview, select="$.nothing[*]", cursor={"select": "$.nothing"})
    assert result["records"] == {"total": 0, "first": []}
    assert result["points"]["total"] == 0
    assert result["cursor"]["next"] is None


async def test_parsing_runs_off_the_event_loop(hass, api, preview, monkeypatch):
    await _connect(hass, api.url)
    threads = []
    loads, select = json.loads, chart.select

    def spy_loads(data, *args, **kwargs):
        if isinstance(data, bytearray):
            threads.append(threading.current_thread())
        return loads(data, *args, **kwargs)

    def spy_select(path, data):
        if data:  # validation compiles the path against {} on the loop
            threads.append(threading.current_thread())
        return select(path, data)

    monkeypatch.setattr(json, "loads", spy_loads)
    monkeypatch.setattr(chart, "select", spy_select)
    await _ok(preview)
    assert len(threads) == 2
    assert threading.main_thread() not in threads


async def test_output_is_capped(hass, api, preview):
    await _connect(hass, api.url)
    records = [
        {"date": _ago(i / 100), "tokens": i, "model": f"m{i % 30}", "pad": "x" * 5000}
        for i in range(600)
    ]
    api.reply = lambda request: web.json_response({"data": records})
    result = await _ok(preview, variables={"all": "$.data[*]"})
    assert result["records"]["total"] == 600
    assert len(result["records"]["first"]) == 5
    assert result["points"]["total"] == 600
    assert result["points"]["series_total"] == 30
    assert len(result["points"]["series"]) == 20
    assert len(result["points"]["series"]["m0"]["latest"]) == 5
    assert len(json.dumps(result)) < 60_000


@pytest.mark.parametrize("auth", ["basic", "bearer"])
async def test_secrets_never_shown(hass, api, preview, caplog, auth):
    caplog.set_level(logging.DEBUG, logger="custom_components.cronchart")
    headers = {"X-API-Key": HEADER}
    extra = {}
    secrets = [HEADER, PARAM, "987654"]
    if auth == "basic":
        extra = {"username": USER, "password": PASSWORD}
        secrets += [USER, PASSWORD, BASIC]
    else:
        headers["Authorization"] = f"Bearer {TOKEN}"
        secrets.append(TOKEN)
    await _connect(
        hass,
        api.url,
        headers=headers,
        params={"api_key": PARAM, "v": "2", "num": "987654"},
        **extra,
    )
    forms = {
        f
        for s in secrets
        for f in (s, quote(s), quote(s, safe=""), quote_plus(s), json.dumps(s)[1:-1])
    }

    def echo(request):
        leak = " | ".join([*forms, str(request.url)])
        record = {
            "date": _ago(1),
            "tokens": 2,
            "model": leak,
            "note": leak,
            leak: leak,
        }
        record = {"num": 987654} | record
        long = "x" * (SHOWN_CHARS - 7) + PARAM
        return web.json_response({"data": [record], "next": leak, "long": long})

    api.reply = echo
    reply = await preview(
        map={"x": "date", "y": "tokens", "split_by": "model", "label": "note"},
        variables={"next": "$.next", "long": "$.long"},
        cursor={"select": "$.next", "format": "raw", "initial_value": "0"},
    )
    assert reply["success"], reply
    replies = [
        reply,
        await preview(map={"x": "note", "y": "tokens"}),
        await preview(map={"x": "date", "y": HEADER}),
        await preview(jq=".[0].note | error"),
        await preview(resource=f"{TOKEN}?x"),
        await preview(f"name: !{TOKEN} x"),
    ]

    output = json.dumps(replies, ensure_ascii=False)
    logs = "\n".join(
        f"{r.getMessage()} {r.exc_text or r.exc_info or ''}"
        for r in caplog.records
        # the test server's access log, and core's debug dump of the request
        if r.name != "aiohttp.access" and "Received" not in r.getMessage()
    )
    for form in forms:
        assert form not in output, form
        assert form not in logs, form
    request = reply["result"]["request"]
    assert request["headers"]["X-API-Key"] == fetch.REDACTED
    assert request["headers"]["Authorization"] == fetch.REDACTED
    assert request["params"]["api_key"] == fetch.REDACTED
    assert reply["result"]["records"]["first"][0]["num"] == fetch.REDACTED
    assert "par a" not in output


async def test_jq(hass, api, preview):
    await _connect(hass, api.url)
    result = await _ok(preview, jq='map(select(.model == "a") | .tokens *= 2)')
    assert result["records"]["total"] == 2
    assert result["records"]["first"][0]["tokens"] == 10


async def test_jq_has_no_environment(hass, monkeypatch):
    monkeypatch.setenv("CRONCHART_TEST", "visible")
    assert await fetch.run_jq(hass, "[env, $ENV]", []) == [{}, {}]


async def test_jq_program_is_not_shell(hass):
    text = "a'b c $(echo pwned) ; exit 1"
    program = f"[{json.dumps(text)}] # ' $(false)"
    assert await fetch.run_jq(hass, program, []) == [text]


@pytest.mark.parametrize(
    ("program", "message"),
    [
        (".[", "syntax error"),
        ("[range(1e9)] | []", "memory"),
        ('range(1e9) | "x" * 1000', "over 10 MB"),
        (".[0] | error", "jq failed"),
        ("{}", "one list"),
        (".,.", "one list"),
        ("empty", "one list"),
    ],
)
async def test_jq_errors(hass, program, message):
    with pytest.raises(fetch.FetchError, match=message) as err:
        await fetch.run_jq(hass, program, ["body-text"])
    assert "body-text" not in str(err.value)


@pytest.fixture
def processes(monkeypatch):
    started = []
    real = asyncio.create_subprocess_exec

    async def spy(*args, **kwargs):
        started.append(await real(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    return started


async def test_jq_timeout_kills(hass, monkeypatch, processes):
    monkeypatch.setattr(fetch, "JQ_TIMEOUT", 0.3)
    with pytest.raises(fetch.FetchError, match="within 0.3 s"):
        await fetch.run_jq(hass, "last(range(1e12))", ["x" * 1_000_000])
    assert processes[0].returncode == -9


async def test_jq_cancel_kills(hass, processes):
    task = asyncio.create_task(fetch.run_jq(hass, "last(range(1e12))", []))
    while not processes:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert processes[0].returncode == -9
