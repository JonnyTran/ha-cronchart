"""Keep the database unchanged while Home Assistant copies it."""

from homeassistant.core import HomeAssistant

from .const import DATA_DB


async def async_pre_backup(hass: HomeAssistant) -> None:
    if db := hass.data.get(DATA_DB):
        await db.async_hold()


async def async_post_backup(hass: HomeAssistant) -> None:
    if db := hass.data.get(DATA_DB):
        db.release()
