"""Mozok in Home Assistant: is it alive, what it says about the home, and its agent as a conversation agent."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .client import Client, MozokError
from .const import CONF_CA, CONF_LEVEL, CONF_MQTT, DOMAIN
from .coordinator import MozokConfigEntry, MozokLink

PLATFORMS = [Platform.CONVERSATION, Platform.SENSOR, Platform.SWITCH]


def client_of(hass: HomeAssistant, entry: MozokConfigEntry) -> Client:
    """The connection this entry was paired for."""
    data = entry.data
    return Client(async_get_clientsession(hass), data[CONF_HOST], data[CONF_PORT], data[CONF_CA], data[CONF_TOKEN], hass.config.language)


def unwanted(entry: MozokConfigEntry) -> set[str]:
    """Unique ids that must not exist now: MQTT already brings them, or this device has no right to them."""
    level, uid = entry.data.get(CONF_LEVEL), entry.unique_id
    out = set()
    if entry.data.get(CONF_MQTT):
        out |= {f"{uid}_state", f"{uid}_problems"}
    if level not in ("act", "full"):
        out.add(f"{uid}_notifications")
    if level != "full":
        out.add(f"{uid}_agent")
    return out


async def async_setup_entry(hass: HomeAssistant, entry: MozokConfigEntry) -> bool:
    """Connect. Mozok being off is not a failure: telling that is what the integration is for."""
    link = entry.runtime_data = MozokLink(hass, entry, client_of(hass, entry))
    await link.restore()
    registry, extra = er.async_get(hass), unwanted(entry)
    for row in er.async_entries_for_config_entry(registry, entry.entry_id):
        if row.unique_id in extra:
            registry.async_remove(row.entity_id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, link.run(), "mozok link")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MozokConfigEntry) -> bool:
    """Disconnect."""
    ir.async_delete_issue(hass, DOMAIN, entry.runtime_data.issue_id)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: MozokConfigEntry) -> None:
    """Removed here: forget the key there too, if Mozok answers."""
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()
    try:
        await client_of(hass, entry).leave()
    except MozokError:
        pass
