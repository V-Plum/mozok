"""Mozok in Home Assistant: is it alive, what it says about the home, and its agent as a conversation agent."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.storage import Store

from .client import Client, MozokError
from .const import AGENT_OFF, CONF_AGENT, CONF_CA, CONF_ELSEWHERE, CONF_LEVEL, CONF_VOICE, DOMAIN, ISSUE_FULL
from .coordinator import MozokConfigEntry, MozokLink
from .session import session_of

PLATFORMS = [Platform.CONVERSATION, Platform.SENSOR, Platform.SWITCH]


def client_of(hass: HomeAssistant, entry: MozokConfigEntry) -> Client:
    """The connection this entry was paired for."""
    data = entry.data
    return Client(session_of(hass), data[CONF_HOST], data[CONF_PORT], data[CONF_CA], data[CONF_TOKEN], hass.config.language)


def unwanted(entry: MozokConfigEntry) -> set[str]:
    """Unique ids that must not exist now: already there by another way, no right to them, or not turned on."""
    level, uid = entry.data.get(CONF_LEVEL), entry.unique_id
    out = set()
    if entry.data.get(CONF_ELSEWHERE):
        out.add(f"{uid}_state")
    if level not in ("act", "full"):
        out.add(f"{uid}_quiet")
    if level not in ("ask", "full") or not entry.data.get(CONF_VOICE) or entry.options.get(CONF_AGENT, AGENT_OFF) == AGENT_OFF:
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
    entry.async_on_unload(entry.add_update_listener(_changed))
    entry.async_create_background_task(hass, link.run(), "mozok link")
    return True


async def _changed(hass: HomeAssistant, entry: MozokConfigEntry) -> None:
    """Options, the level or the address changed: set up again."""
    hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: MozokConfigEntry) -> bool:
    """Disconnect."""
    ir.async_delete_issue(hass, DOMAIN, entry.runtime_data.issue_id)
    if entry.disabled_by:  # on a mere reload it stays: deleting it would forget that the person chose to ignore it
        ir.async_delete_issue(hass, DOMAIN, entry.runtime_data.full_id)
    await entry.runtime_data.save()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: MozokConfigEntry) -> None:
    """Removed here: forget the key there too, if Mozok answers."""
    ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_FULL}_{entry.entry_id}")
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()
    try:
        await client_of(hass, entry).leave()
    except MozokError:
        pass
