"""One HTTP session for all Mozoks, without a cookie jar."""

from __future__ import annotations

import aiohttp

from homeassistant.const import EVENT_HOMEASSISTANT_CLOSE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.util.hass_dict import HassKey

from .client import cookieless
from .const import DOMAIN

_SESSION: HassKey[aiohttp.ClientSession] = HassKey(f"{DOMAIN}_session")


@callback
def session_of(hass: HomeAssistant) -> aiohttp.ClientSession:
    """Not Home Assistant's shared session: that one remembers cookies, and ours is the key."""
    if _SESSION not in hass.data:
        session = hass.data[_SESSION] = async_create_clientsession(hass, auto_cleanup=False, cookie_jar=cookieless())

        @callback
        def close(_event) -> None:
            session.detach()

        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_CLOSE, close)
    return hass.data[_SESSION]
