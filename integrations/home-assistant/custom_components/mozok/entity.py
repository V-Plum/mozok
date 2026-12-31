"""What all entities of one Mozok share."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .coordinator import MozokConfigEntry


class MozokEntity(Entity):
    """Updated by the live channel."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: MozokConfigEntry, key: str) -> None:
        self.link = entry.runtime_data
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(entry.unique_id))}, name=entry.title, manufacturer="Mozok", entry_type=DeviceEntryType.SERVICE,
            configuration_url=self.link.client.base,
        )

    @property
    def available(self) -> bool:
        """Known only while connected."""
        return self.link.connected and self.link.data is not None

    async def async_added_to_hass(self) -> None:
        """Listen to the channel."""
        self.async_on_remove(async_dispatcher_connect(self.hass, self.link.signal, self.async_write_ha_state))
