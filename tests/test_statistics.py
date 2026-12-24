"""Charts of Home Assistant's long-term statistics."""

import json
from datetime import timedelta

import pytest
from homeassistant.components.recorder import get_instance, history
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.cronchart import chart, document
from custom_components.cronchart.const import DATA_CHARTS, DATA_DB, DOMAIN

from test_schedule import YEARLY, _connection, _enable, _settle  # noqa: F401

DOC = {
    "chart": "power",
    "connection": "my_api",
    "statistics": "sensor.power",
    "cron": YEARLY,
    "keep": "2d",
    "card": {},
}
HOUR = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)


def _row(hours_ago):
    start = dt_util.as_local(HOUR - timedelta(hours=hours_ago)).isoformat()
    return {"id": "sensor.power", "start": start, "mean": hours_ago, "min": 0, "max": 2 * hours_ago}


@pytest.fixture
async def ws(recorder_mock, hass, hass_ws_client):
    meta = {
        "mean_type": StatisticMeanType.ARITHMETIC,
        "has_sum": False,
        "name": None,
        "source": "recorder",
        "statistic_id": "sensor.power",
        "unit_class": None,
        "unit_of_measurement": "W",
    }
    rows = [
        {"start": HOUR - timedelta(hours=h), "mean": h, "min": 0, "max": 2 * h}
        for h in (3, 2, 100)
    ]
    async_import_statistics(hass, meta, rows)
    await async_wait_recording_done(hass)
    _connection(hass, "http://unused.invalid")
    assert await async_setup_component(hass, DOMAIN, {})
    client = await hass_ws_client(hass)

    async def preview(doc):
        await client.send_json_auto_id({"type": "cronchart/preview", "yaml": json.dumps(doc), "full": True})
        return await client.receive_json()

    return preview


async def test_rows_in_local_time_within_keep(hass, ws):
    result = (await ws(DOC))["result"]
    assert result["request"] == {"statistics": ["sensor.power"], "period": "hour"}
    assert result["response"] == [_row(3), _row(2)]
    assert not result["response"][0]["start"].endswith("+00:00")
    longer = (await ws(DOC | {"keep": "5d"}))["result"]
    assert longer["response"] == [_row(100), _row(3), _row(2)]


async def test_joined_with_a_request(hass, ws, api):
    doc = {k: v for k, v in DOC.items() if k != "statistics"} | {
        "requests": {"power": {"statistics": "sensor.power"}, "usage": {"path": f"{api.url}/usage"}},
        "jq": "[{n: (.power | length), currency: .usage.meta.currency}]",
    }
    result = (await ws(doc))["result"]
    assert result["records"]["first"] == [{"n": 2, "currency": "USD"}]
    assert result["requests"]["power"] == {"statistics": ["sensor.power"], "period": "hour"}


async def test_unknown_id_keeps_the_old_data(hass, ws):
    since = dt_util.as_local(dt_util.utcnow() - timedelta(days=2)).strftime("%Y-%m-%d")
    error = (await ws(DOC | {"statistics": ["sensor.power", "sensor.gone"]}))["error"]["message"]
    assert error.startswith(f"no statistics for sensor.gone since {since}")
    assert error.endswith(": the sensor needs a state_class")

    await hass.data[DATA_CHARTS].async_create_item({"yaml": json.dumps(DOC)})
    await _settle(hass)
    before = await hass.data[DATA_DB].async_state("power")
    assert before.variables["records"] == [_row(3), _row(2)]
    get_instance(hass).async_clear_statistics(["sensor.power"])
    await async_wait_recording_done(hass)
    entry = hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, "my_api")
    await entry.runtime_data["power"].async_refresh()
    assert not entry.runtime_data["power"].last_update_success
    assert await hass.data[DATA_DB].async_state("power") == before


async def test_attributes_are_not_recorded(hass, ws):
    start = dt_util.utcnow()
    await hass.data[DATA_CHARTS].async_create_item({"yaml": json.dumps(DOC)})
    await _settle(hass)
    await async_wait_recording_done(hass)
    entity = "sensor.cronchart_power"
    live = hass.states.get(entity)
    assert {"revision", "cursor", "rows"} <= live.attributes.keys()
    states = await get_instance(hass).async_add_executor_job(
        history.state_changes_during_period, hass, start, None, entity
    )
    stored = states[entity][-1]
    assert stored.state == live.state
    assert not {"revision", "cursor", "rows"} & stored.attributes.keys()


@pytest.mark.parametrize(
    "doc",
    [
        DOC | {"path": "/x", "timeout": 5},
        {k: v for k, v in DOC.items() if k != "statistics"}
        | {"requests": {"a": {"statistics": "sensor.power", "path": "/x"}}},
    ],
)
def test_not_with_http_keys(doc):
    with pytest.raises(ValueError, match="'statistics' reads Home Assistant's history and cannot have path"):
        document.parse(json.dumps(doc))


def test_an_edit_fetches_again():
    old = document.parse(json.dumps(DOC))
    assert chart.needs_reset(old, document.parse(json.dumps(DOC | {"statistics": "sensor.other"})))
    assert chart.needs_reset(old, document.parse(json.dumps(DOC | {"period": "day"})))
    assert not chart.needs_reset(old, document.parse(json.dumps(DOC | {"card": {"header": {}}})))
