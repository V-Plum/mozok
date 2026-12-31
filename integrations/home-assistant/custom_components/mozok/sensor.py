"""Sensors: is Mozok running, how many problems it sees, how many requests wait for a person."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import unwanted
from .const import ACCESS_OFF, LOST, RESTARTING, RUNNING, STOPPED
from .coordinator import MozokConfigEntry
from .entity import MozokEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: MozokConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Skip what is already there by another way."""
    skip = unwanted(entry)
    every = [MozokState(entry, "state"), MozokCount(entry, "problems"), MozokCount(entry, "waiting")]
    async_add_entities(one for one in every if one.unique_id not in skip)


class MozokState(MozokEntity, SensorEntity):
    """Always available: "lost" has to be visible, not "unavailable"."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [RUNNING, STOPPED, ACCESS_OFF, RESTARTING, LOST]
    available = True

    @property
    def native_value(self) -> str | None:
        """The last word of Mozok."""
        return self.link.life


class MozokCount(MozokEntity, SensorEntity):
    """A number from the short state."""

    _unrecorded_attributes = frozenset({"titles"})

    def __init__(self, entry: MozokConfigEntry, key: str) -> None:
        super().__init__(entry, key)
        self._key = key

    @property
    def native_value(self) -> int | None:
        """The count."""
        return (self.link.data or {}).get(self._key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """What exactly is wrong; not written to the database."""
        return {"titles": (self.link.data or {}).get("titles", [])} if self._key == "problems" else None
