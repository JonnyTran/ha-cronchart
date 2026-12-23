from homeassistant.data_entry_flow import FlowResultType

from custom_components.cronchart.const import DATA_CHARTS, DATA_DB

from test_storage import SECRET, _connection, _enable, _save, _setup, _yaml  # noqa: F401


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


async def test_no_charts(hass):
    entry, _ = _connection(hass), _connection(hass, "second")
    await _setup(hass)
    await _create(hass, connection="second")
    flow = await _open(hass, entry)
    assert (flow["type"], flow["reason"]) == (FlowResultType.ABORT, "no_charts")


async def test_edit_keeps_text_and_rows(hass):
    entry = _connection(hass)
    await _setup(hass)
    text = await _create(hass)
    await _save(hass.data[DATA_DB], chart_id="api_usage", cursor=5)

    flow = await _open(hass, entry)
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
    flow = await _open(hass, entry)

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

    flow = await _open(hass, entry)
    assert flow["step_id"] == "init"
    flow = await _answer(hass, flow, chart="second")
    assert _shown(flow) == second

    await hass.data[DATA_CHARTS].async_delete_item("second")
    flow = await _answer(hass, flow, yaml=second)
    assert flow["errors"] == {"base": "invalid_chart"}
    assert "second" not in hass.data[DATA_CHARTS].data
