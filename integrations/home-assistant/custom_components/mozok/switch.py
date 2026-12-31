"""The same "notifications" switch as in the Mozok window."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import unwanted
from .client import MozokError
from .const import DOMAIN
from .coordinator import MozokConfigEntry
from .entity import MozokEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(hass: HomeAssistant, entry: MozokConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Only for a device that may act."""
    one = MozokNotifications(entry, "notifications")
    if one.unique_id not in unwanted(entry):
        async_add_entities([one])


class MozokNotifications(MozokEntity, SwitchEntity):
    """Off — Mozok is muted until turned on here or there."""

    @property
    def is_on(self) -> bool | None:
        """Mozok's own word, whoever changed it."""
        mute = (self.link.data or {}).get("mute")
        return None if mute is None else not mute.get("active")

    async def _mute(self, minutes: int | None) -> None:
        try:
            await self.link.client.mute(minutes)
        except MozokError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="refused", translation_placeholders={"error": str(err)}) from err
        if self.link.data is not None:
            self.link.data = {**self.link.data, "mute": {"active": minutes is not None, "until": minutes}}
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Notifications on."""
        await self._mute(None)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Muted until turned on."""
        await self._mute(0)
