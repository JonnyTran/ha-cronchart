import json

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cronchart.const import DOMAIN
from custom_components.cronchart.diagnostics import (
    async_get_config_entry_diagnostics,
)

SECRETS = {
    "headers": {"X-API-Key": "s3cret-header"},
    "params": {"api_key": "s3cret-param"},
    "username": "s3cret-user",
    "password": "s3cret-pass",
}
USER_INPUT = {"name": "My API", "url": "https://api.example.com/base", **SECRETS}


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    pass


def _entry(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="My API",
        unique_id="my_api",
        data={"url": USER_INPUT["url"], **SECRETS},
    )
    entry.add_to_hass(hass)
    return entry


async def _submit(hass, user_input):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )


async def test_create(hass):
    result = await _submit(hass, USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "My API"
    assert result["result"].unique_id == "my_api"
    assert result["data"] == {"url": USER_INPUT["url"], **SECRETS}


async def test_create_without_secrets(hass):
    result = await _submit(hass, {"name": "Open", "url": "http://10.0.0.2:8080"})
    assert result["data"] == {
        "url": "http://10.0.0.2:8080",
        "headers": {},
        "params": {},
        "username": "",
        "password": "",
    }


async def test_numbers_become_text(hass):
    result = await _submit(hass, USER_INPUT | {"params": {"v": 2}})
    assert result["data"]["params"] == {"v": "2"}


async def test_duplicate_name(hass):
    _entry(hass)
    result = await _submit(hass, USER_INPUT | {"name": "my api"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("name", " ", "invalid_name"),
        ("name", "!!!", "invalid_name"),
        ("url", "api.example.com", "invalid_url"),
        ("url", "ftp://example.com", "invalid_url"),
        ("url", "https://", "invalid_url"),
        ("url", "https://user:pw@example.com", "invalid_url"),
        ("url", "https://@example.com", "invalid_url"),
        ("url", "https://example.com?key=1", "invalid_url"),
        ("url", "https://example.com?", "invalid_url"),
        ("url", "https://example.com#frag", "invalid_url"),
        ("url", "https://example.com:99999", "invalid_url"),
        ("url", "https://exa mple.com", "invalid_url"),
        ("headers", "X-API-Key: abc", "invalid_headers"),
        ("headers", ["a"], "invalid_headers"),
        ("headers", {"bad name": "v"}, "invalid_headers"),
        ("headers", {"X-A": "v\r\nX-B: w"}, "invalid_headers"),
        ("headers", {"X-A": {"nested": 1}}, "invalid_headers"),
        ("params", {"a": None}, "invalid_params"),
        ("params", {"a": True}, "invalid_params"),
        ("params", {"a": [1]}, "invalid_params"),
        ("params", {1: "a"}, "invalid_params"),
        ("username", "a:b", "invalid_username"),
    ],
)
async def test_invalid_input(hass, field, value, error):
    result = await _submit(hass, USER_INPUT | {field: value})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {field: error}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_auth_conflict(hass):
    result = await _submit(
        hass, USER_INPUT | {"headers": {"authorization": "Bearer x"}}
    )
    assert result["errors"] == {"base": "auth_conflict"}


async def test_reauth(hass):
    entry = _entry(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    schema = result["data_schema"].schema
    assert [str(k) for k in schema] == ["headers", "params", "username", "password"]
    for key, selector in schema.items():
        assert not key.description  # suggested values
        assert "s3cret" not in repr((key.default, selector.serialize()))
    # core fills {name} for the title
    assert result["description_placeholders"] == {"name": "My API"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"headers": "nope"}
    )
    assert result["errors"] == {"headers": "invalid_headers"}
    assert all(not key.description for key in result["data_schema"].schema)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"headers": {"Authorization": "Bearer new"}}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.title == "My API"
    assert entry.unique_id == "my_api"
    assert entry.data == {
        "url": USER_INPUT["url"],
        "headers": {"Authorization": "Bearer new"},
        "params": {},
        "username": "",
        "password": "",
    }


async def test_diagnostics(hass):
    diagnostics = await async_get_config_entry_diagnostics(hass, _entry(hass))
    assert "s3cret" not in json.dumps(diagnostics)
    assert list(diagnostics["data"]["headers"]) == ["X-API-Key"]
    assert list(diagnostics["data"]["params"]) == ["api_key"]
    assert diagnostics["data"]["url"] == USER_INPUT["url"]


async def test_load_unload(hass):
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
