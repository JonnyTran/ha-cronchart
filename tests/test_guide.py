import pytest
from probatio import to_json_schema

from custom_components.cronchart import document
from custom_components.cronchart.guide import EXAMPLE, GUIDE, SEE_GUIDE

from test_storage import _connection, _enable, _setup  # noqa: F401


def test_example_is_valid():
    assert document.check(document.parse(EXAMPLE), "https://example.com") == 14 * 86400


@pytest.mark.parametrize("key", [str(k) for k in document.CHART | document.REQUEST | document.STATISTICS | document.REQUESTS])
def test_every_key_is_described(key):
    assert f"{key}: " in GUIDE.partition("\nKeys:")[2]


async def test_ha_mcp_sees_it(hass):
    """ha_mcp describes commands with probatio's strict JSON schema."""
    _connection(hass)
    await _setup(hass)
    for command, text in {
        "cronchart/preview": GUIDE,
        "cronchart/charts/create": SEE_GUIDE,
        "cronchart/charts/update": SEE_GUIDE,
    }.items():
        schema = to_json_schema(hass.data["websocket_api"][command][1], strict=True)
        assert schema["properties"]["yaml"]["description"] == text
