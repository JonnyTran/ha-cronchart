import pytest
from homeassistant.data_entry_flow import FlowResultType

from custom_components.cronchart.const import DATA_CHARTS, DATA_DB
from custom_components.cronchart.document import parse

from test_storage import (  # noqa: F401
    SECRET,
    _connection,
    _enable,
    _save,
    _setup,
    _yaml,
)


async def _open(hass, entry):
    return await hass.config_entries.options.async_init(entry.entry_id)


async def _answer(hass, flow, **data):
    result = await hass.config_entries.options.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done(wait_background_tasks=True)
    return result


def _shown(flow):
    (key,) = flow["data_schema"].schema
    return key.description["suggested_value"]


async def _create(hass, **changes):
    text = _yaml(**changes)
    await hass.data[DATA_CHARTS].async_create_item({"yaml": text})
    await hass.async_block_till_done(wait_background_tasks=True)
    return text


async def test_no_charts_creates_one_that_fetches(hass, api):
    entry = _connection(hass)
    hass.config_entries.async_update_entry(entry, data=entry.data | {"url": api.url})
    await _setup(hass)
    flow = await _open(hass, entry)
    assert flow["step_id"] == "create"
    assert parse(_shown(flow))["connection"] == "my_api"

    done = await _answer(hass, flow, yaml=_yaml())
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert hass.data[DATA_CHARTS].ids("my_api") == ["api_usage"]
    assert api.seen
    assert hass.states.get("sensor.cronchart_api_usage")


async def test_new_chart_next_to_others(hass):
    entry = _connection(hass)
    await _setup(hass)
    await _create(hass)
    flow = await _open(hass, entry)
    assert (flow["type"], flow["menu_options"]) == (
        FlowResultType.MENU,
        ["create", "pick"],
    )
    flow = await _answer(hass, flow, next_step_id="create")
    assert flow["step_id"] == "create"
    done = await _answer(hass, flow, yaml=_shown(flow))
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert hass.data[DATA_CHARTS].ids("my_api") == ["api_usage", "new_chart"]


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("chart: [", "bad YAML"),
        (_yaml(), "already exists"),
        (_yaml(chart="other", connection="second"), "must be 'my_api'"),
        # without connection: it would default to the chart name, another entry
        (_yaml(chart="second").replace('"connection": "my_api", ', ""), "must be"),
    ],
)
async def test_create_shows_errors_and_overwrites_nothing(hass, text, error):
    entry, _ = _connection(hass), _connection(hass, "second")
    await _setup(hass)
    existing = await _create(hass, card={"graph_span": "1d"})
    flow = await _open(hass, entry)
    flow = await _answer(hass, flow, next_step_id="create")
    flow = await _answer(hass, flow, yaml=text)
    assert flow["errors"] == {"base": "invalid_chart"}
    assert error in flow["description_placeholders"]["error"]
    assert _shown(flow) == text
    assert set(hass.data[DATA_CHARTS].data) == {"api_usage"}
    assert hass.data[DATA_CHARTS].data["api_usage"]["yaml"] == existing


async def test_deleted_before_pick(hass):
    entry = _connection(hass)
    await _setup(hass)
    await _create(hass)
    flow = await _open(hass, entry)
    await hass.data[DATA_CHARTS].async_delete_item("api_usage")
    flow = await _answer(hass, flow, next_step_id="pick")
    assert (flow["type"], flow["reason"]) == (FlowResultType.ABORT, "no_charts")


async def test_edit_keeps_text_and_rows(hass):
    entry = _connection(hass)
    await _setup(hass)
    text = await _create(hass)
    await _save(hass.data[DATA_DB], chart_id="api_usage", cursor=5)

    flow = await _answer(hass, await _open(hass, entry), next_step_id="pick")
    assert flow["step_id"] == "edit"
    assert _shown(flow) == text

    (selector,) = flow["data_schema"].schema.values()
    assert selector.serialize() == {"selector": {"template": {"preview": False}}}

    edited = "# not Jinja: {% {{\n" + _yaml(card={"graph_span": "7d"}) + "\n"
    done = await _answer(hass, flow, yaml=edited)
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {}
    assert hass.data[DATA_CHARTS].data["api_usage"]["yaml"] == edited
    assert (await hass.data[DATA_DB].async_state("api_usage")).cursor == 5


async def test_invalid_is_shown_and_not_saved(hass):
    entry = _connection(hass)
    await _setup(hass)
    text = await _create(hass)
    flow = await _answer(hass, await _open(hass, entry), next_step_id="pick")

    bad = _yaml(connection=SECRET)
    flow = await _answer(hass, flow, yaml=bad)
    assert flow["errors"] == {"base": "invalid_chart"}
    assert "unknown connection" in flow["description_placeholders"]["error"]
    assert SECRET not in flow["description_placeholders"]["error"]
    assert _shown(flow) == bad
    assert hass.data[DATA_CHARTS].data["api_usage"]["yaml"] == text

    done = await _answer(hass, flow, yaml=_yaml(cron="0 * * * *"))
    assert done["type"] is FlowResultType.CREATE_ENTRY


async def test_pick_a_chart_and_deleted_meanwhile(hass):
    entry = _connection(hass)
    await _setup(hass)
    await _create(hass)
    second = await _create(hass, chart="second")

    flow = await _answer(hass, await _open(hass, entry), next_step_id="pick")
    assert flow["step_id"] == "pick"
    flow = await _answer(hass, flow, chart="second")
    assert _shown(flow) == second

    await hass.data[DATA_CHARTS].async_delete_item("second")
    flow = await _answer(hass, flow, yaml=second)
    assert flow["errors"] == {"base": "invalid_chart"}
    assert "second" not in hass.data[DATA_CHARTS].data
