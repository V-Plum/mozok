"""Keeps the live channel to Mozok and tells "switched off on purpose" from "gone"."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import aiohttp

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .client import CannotConnect, Client, NotPaired, WrongServer
from .const import CONF_ELSEWHERE, CONF_LEVEL, CONF_VOICE, DOMAIN, GONE_AFTER, ISSUE_GONE, LOST, LOST_AFTER, ON_PURPOSE, RESTARTING, RUNNING

_LOGGER = logging.getLogger(__name__)
RETRY = (2, 5, 10, 20, 30)
REFUSED_RETRY = 60  # refused or a wrong certificate: a person has to act, but it may also pass by itself

type MozokConfigEntry = ConfigEntry[MozokLink]


class MozokLink:
    """One Mozok: its last word, its last state, and the repair issue when it falls silent."""

    def __init__(self, hass: HomeAssistant, entry: MozokConfigEntry, client: Client) -> None:
        self.hass, self.entry, self.client = hass, entry, client
        self.life: str | None = None  # not heard from yet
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
        if saved and saved.get("life") in ON_PURPOSE:
            self._set(saved["life"])

    @callback
    def _set(self, life: str | None) -> None:
        if life == self.life:
            return
        self.life = life
        # Only "on purpose" matters after a restart; anything else is then "not heard from yet".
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
                pause = None
                try:
                    async with await self.client.events() as ws:
                        async for message in ws:
                            if message.type is not aiohttp.WSMsgType.TEXT:
                                break
                            tries = 0
                            self._take(message.data)
                    if ws.close_code == 4401:
                        raise NotPaired("revoked")
                except NotPaired:
                    self._refused("revoked")
                    self._alive()  # it answered with the right certificate: alive, it just does not know us
                    pause = REFUSED_RETRY
                except WrongServer:
                    # Something else answers at the address. That says nothing about Mozok: the silence goes on.
                    self._refused("another certificate")
                    pause = REFUSED_RETRY
                except (CannotConnect, aiohttp.ClientError, OSError, TimeoutError) as err:
                    _LOGGER.debug("Mozok does not answer: %r", err)
                if pause is None:
                    self._drop()
                    pause = RETRY[min(tries, len(RETRY) - 1)]
                    tries += 1
                await asyncio.sleep(pause)
        finally:
            watch.cancel()

    @callback
    def _refused(self, why: str) -> None:
        """Ask a person to pair again, and keep trying: the refusal may pass."""
        self._drop()
        if not self._asked():
            _LOGGER.warning("Mozok does not accept this Home Assistant (%s): pair it again if this does not pass", why)
            self.entry.async_start_reauth(self.hass)

    def _asked(self) -> list[str]:
        return [
            flow["flow_id"] for flow in self.hass.config_entries.flow.async_progress_by_handler(DOMAIN, include_uninitialized=True)
            if flow["context"].get("source") == SOURCE_REAUTH and flow["context"].get("entry_id") == self.entry.entry_id
        ]

    @callback
    def _alive(self) -> None:
        """Not silent, though not connected."""
        self._quiet_since = None
        self._set(None)
        ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
        self._tell()

    @callback
    def _take(self, text: str) -> None:
        try:
            message = json.loads(text)
        except ValueError:
            return
        kind = message.get("type") if isinstance(message, dict) else None
        if kind == "bye":
            self._set(message["state"] if message.get("state") in ON_PURPOSE else RESTARTING)
            return
        if kind not in ("state", "ping"):
            return
        self._quiet_since = None
        fresh = not self.connected or kind == "state"
        self.connected = True
        if fresh:
            for flow_id in self._asked():  # accepted after all: nothing to ask about
                self.hass.config_entries.flow.async_abort(flow_id)
        self._set(RUNNING)
        ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
        if kind == "state":
            self.data = message
            self._follow(message)
        if fresh:
            self._tell()

    @callback
    def _follow(self, message: dict[str, Any]) -> None:
        """Another level or other settings in Mozok: other entities make sense. The entry reloads by itself."""
        now = {key: message[key] for key in (CONF_LEVEL, CONF_ELSEWHERE, CONF_VOICE) if message.get(key) is not None}
        if any(self.entry.data.get(key) != value for key, value in now.items()):
            self.hass.config_entries.async_update_entry(self.entry, data={**self.entry.data, **now})

    @callback
    def _drop(self) -> None:
        if self._quiet_since is None:
            self._quiet_since = time.monotonic()
        if self.connected:
            self.connected = False
            self._tell()

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(10)
            self.check()

    @callback
    def check(self) -> None:
        """Silent and not on purpose: soon "lost", later a repair issue. Both go away by themselves when Mozok answers."""
        if self.life in ON_PURPOSE or self._quiet_since is None:
            return
        silent = time.monotonic() - self._quiet_since
        if silent >= LOST_AFTER and self.life in (RUNNING, None):  # a short break is not worth an alarm
            self._set(LOST)
            self._tell()
        if silent < GONE_AFTER:
            return
        if self.life != LOST:  # it promised to come back and did not
            self._set(LOST)
            self._tell()
        ir.async_create_issue(
            self.hass, DOMAIN, self.issue_id, is_fixable=False, severity=ir.IssueSeverity.ERROR, translation_key=ISSUE_GONE,
            translation_placeholders={"name": self.entry.title},
        )
