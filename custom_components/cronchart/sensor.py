"""When each chart was last fetched; the card watches this entity."""

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .coordinator import ChartCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(ChartSensor(c) for c in entry.runtime_data.values())


class ChartSensor(CoordinatorEntity[ChartCoordinator], SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, coordinator: ChartCoordinator) -> None:
        super().__init__(coordinator)
        self.entity_id = f"sensor.cronchart_{coordinator.chart_id}"
        self._attr_unique_id = coordinator.chart_id
        self._attr_name = coordinator.chart_id

    @property
    def available(self) -> bool:
        # stored data stays valid after a failed tick, and open cards need the attributes
        return True

    @property
    def native_value(self) -> datetime | None:
        last_run = self.coordinator.data.last_run
        return None if last_run is None else dt_util.utc_from_timestamp(last_run)

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data
        return {"revision": data.revision, "cursor": data.cursor, "rows": data.rows}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.coordinator.sensor = self
