"""Config entry diagnostics without secrets."""

from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HEADERS,
    CONF_PARAMS,
    CONF_PASSWORD,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    data = async_redact_data(dict(entry.data), {CONF_USERNAME, CONF_PASSWORD})
    for key in (CONF_HEADERS, CONF_PARAMS):
        data[key] = dict.fromkeys(data[key], REDACTED)
    return {"title": entry.title, "data": data}
