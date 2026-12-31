"""Keeps the live channel to Mozok and tells "switched off on purpose" from "gone"."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .client import CannotConnect, Client, NotPaired, WrongServer
from .const import CONF_LEVEL, CONF_MQTT, DOMAIN, GONE_AFTER, ISSUE_GONE, LOST, RESTARTING, RUNNING, STOPPED

_LOGGER = logging.getLogger(__name__)
RETRY = (2, 5, 10, 20, 30)

type MozokConfigEntry = ConfigEntry[MozokLink]


class MozokLink:
    """One Mozok: its last word, its last state, and the repair issue when it falls silent."""

    def __init__(self, hass: HomeAssistant, entry: MozokConfigEntry, client: Client) -> None:
        self.hass, self.entry, self.client = hass, entry, client
        self.life = LOST
        self.data: dict[str, Any] | None = None
        self.connected = False
        self.signal = f"{DOMAIN}_{entry.entry_id}"
        self._store: Store[dict[str, str]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._quiet_since: float | None = time.monotonic()

    @property
    def issue_id(self) -> str:
        """The id of the repair issue."""
        return f"{ISSUE_GONE}_{self.entry.entry_id}"

    async def restore(self) -> None:
        """Mozok switched off on purpose before Home Assistant restarted is still switched off on purpose."""
        saved = await self._store.async_load()
        if saved and saved.get("life") == STOPPED:
            self._set(STOPPED)

    @callback
    def _set(self, life: str) -> None:
        if life == self.life:
            return
        self.life = life
        # Only these two are worth remembering: anything else after a restart is "not heard from yet".
        self._store.async_delay_save(lambda: {"life": self.life}, 1)

    @callback
    def _tell(self) -> None:
        async_dispatcher_send(self.hass, self.signal)

    async def run(self) -> None:
        """Stay connected until the entry is unloaded."""
        tries = 0
        watch = self.entry.async_create_background_task(self.hass, self._watch(), "mozok watch")
        try:
            while True:
                try:
                    async with await self.client.events() as ws:
                        async for message in ws:
                            if message.type is not aiohttp.WSMsgType.TEXT:
                                break
                            tries = 0
                            self._take(message.data)
                    if ws.close_code == 4401:
                        raise NotPaired("revoked")
                except (NotPaired, WrongServer) as err:
                    # Refused at the door or revoked. Mozok itself is alive in the first case, so this is not "gone".
                    self._drop()
                    self._quiet_since = None
                    _LOGGER.warning("Mozok no longer accepts this Home Assistant (%s): pair it again", type(err).__name__)
                    self.entry.async_start_reauth(self.hass)
                    return
                except (CannotConnect, aiohttp.ClientError, OSError, TimeoutError) as err:
                    _LOGGER.debug("Mozok does not answer: %r", err)
                self._drop()
                await asyncio.sleep(RETRY[min(tries, len(RETRY) - 1)])
                tries += 1
        finally:
            watch.cancel()

    @callback
    def _take(self, text: str) -> None:
        try:
            message = json.loads(text)
        except ValueError:
            return
        kind = message.get("type") if isinstance(message, dict) else None
        if kind == "bye":
            self._set(STOPPED if message.get("state") == STOPPED else RESTARTING)
            return
        if kind not in ("state", "ping"):
            return
        self._quiet_since = None
        fresh = not self.connected or kind == "state"
        self.connected = True
        self._set(RUNNING)
        ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
        if kind == "state":
            self.data = message
            self._follow(message)
        if fresh:
            self._tell()

    @callback
    def _follow(self, message: dict[str, Any]) -> None:
        """Another level, or MQTT turned on in Mozok: other entities make sense, so set the entry up again."""
        now = {CONF_LEVEL: message.get("level"), CONF_MQTT: bool(message.get("mqtt"))}
        if any(self.entry.data.get(key) != value for key, value in now.items()):
            self.hass.config_entries.async_update_entry(self.entry, data={**self.entry.data, **now})
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)

    @callback
    def _drop(self) -> None:
        if self._quiet_since is None:
            self._quiet_since = time.monotonic()
        if self.connected or self.life == RUNNING:
            self.connected = False
            if self.life == RUNNING:  # no goodbye
                self._set(LOST)
            self._tell()

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(10)
            self.check()

    @callback
    def check(self) -> None:
        """Silent for too long and not on purpose: a repair issue. It goes away by itself when Mozok answers."""
        if self.life == STOPPED or self._quiet_since is None or time.monotonic() - self._quiet_since < GONE_AFTER:
            return
        if self.life != LOST:  # it promised to come back and did not
            self._set(LOST)
            self._tell()
        ir.async_create_issue(
            self.hass, DOMAIN, self.issue_id, is_fixable=False, severity=ir.IssueSeverity.ERROR, translation_key=ISSUE_GONE,
            translation_placeholders={"name": self.entry.title},
        )
