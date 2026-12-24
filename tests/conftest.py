import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from pytest_homeassistant_custom_component.common import mock_component


@pytest.fixture(autouse=True)
def _database(monkeypatch, tmp_path):
    # the test config directory is shared and inside site-packages
    monkeypatch.setattr(
        "custom_components.cronchart.db.FILE", str(tmp_path / "cronchart.db")
    )


@pytest.fixture(autouse=True)
def _frontend(request):
    # the real one needs the home-assistant-frontend package
    if "hass" in request.fixturenames:
        # the recorder must be set up before hass
        if "recorder_mock" in request.fixturenames:
            request.getfixturevalue("recorder_mock")
        hass = request.getfixturevalue("hass")
        mock_component(hass, "frontend")
        hass.data[DATA_EXTRA_MODULE_URL] = set()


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
