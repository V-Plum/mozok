"""Pairing: find Mozok (or type its address), compare the key, enter the code from the Mozok window."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_CODE, CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .client import CannotConnect, Client, MozokError, NotEncrypted, WrongServer, fetch_ca, short_key
from .const import API, CONF_CA, CONF_LEVEL, CONF_MQTT, DEFAULT_PORT, DOMAIN

_LOGGER = logging.getLogger(__name__)


class MozokConfigFlow(ConfigFlow, domain=DOMAIN):
    """Every way in ends at the same step: key and code."""

    VERSION = 1

    def __init__(self) -> None:
        self._host, self._port, self._ca, self._name = "", DEFAULT_PORT, "", "Mozok"

    async def _reach(self) -> str | None:
        """Read the certificate; returns an error key."""
        try:
            self._ca = await fetch_ca(async_get_clientsession(self.hass), self._host, self._port)
        except CannotConnect:
            return "cannot_connect"
        except NotEncrypted:
            return "not_encrypted"
        except WrongServer:
            return "wrong_name"
        return None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The address by hand."""
        errors = {}
        if user_input is not None:
            self._host, self._port = user_input[CONF_HOST].strip(), user_input[CONF_PORT]
            error = await self._reach()
            if error is None:
                self._name = self._host
                return await self.async_step_pair()
            errors["base"] = error
        schema = vol.Schema({vol.Required(CONF_HOST): str, vol.Required(CONF_PORT, default=DEFAULT_PORT): vol.All(vol.Coerce(int), vol.Range(1, 65535))})
        return self.async_show_form(step_id="user", data_schema=self.add_suggested_values_to_schema(schema, user_input), errors=errors)

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """Mozok announced itself."""
        uid = discovery_info.properties.get("id")
        if not uid:
            return self.async_abort(reason="not_encrypted")
        self._host, self._port = str(discovery_info.ip_address), discovery_info.port or DEFAULT_PORT
        await self.async_set_unique_id(uid)
        # A known Mozok at a new address. Anyone can announce this, but nothing is sent before the certificate matches.
        self._abort_if_unique_id_configured(updates={CONF_HOST: self._host, CONF_PORT: self._port})
        if error := await self._reach():
            return self.async_abort(reason=error)
        self._name = str(discovery_info.properties.get("name") or self._host)[:60]
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_pair()

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Revoked, or Mozok has a new certificate."""
        self._host, self._port = entry_data[CONF_HOST], entry_data[CONF_PORT]
        self._name = self._get_reauth_entry().title
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Read the certificate again only when the person is here."""
        errors = {}
        if user_input is not None:
            error = await self._reach()
            if error is None:
                return await self.async_step_pair()
            errors["base"] = error
        return self.async_show_form(step_id="reauth_confirm", errors=errors, description_placeholders={"name": self._name})

    async def async_step_pair(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Compare the key, enter the code."""
        errors: dict[str, str] = {}
        refusal = ""
        if user_input is not None:
            client = Client(async_get_clientsession(self.hass), self._host, self._port, self._ca, lang=self.hass.config.language)
            try:
                token = await client.pair("".join(user_input[CONF_CODE].split()), "Home Assistant")
                info = await client.info()
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except WrongServer:
                return self.async_abort(reason="wrong_name")
            except NotEncrypted:
                return self.async_abort(reason="not_encrypted")
            except MozokError as err:
                errors["base"], refusal = "refused", str(err)
            else:
                return await self._finish(client, token, info)
        return self.async_show_form(
            step_id="pair", data_schema=vol.Schema({vol.Required(CONF_CODE): str}), errors=errors,
            description_placeholders={"name": self._name, "key": short_key(self._ca), "error": refusal},
        )

    async def _finish(self, client: Client, token: str, info: dict[str, Any]) -> ConfigFlowResult:
        async def undo(reason: str) -> ConfigFlowResult:
            """Paired, but not for use: do not leave the device in Mozok."""
            try:
                await client.leave()
            except MozokError:
                _LOGGER.debug("the unused pairing stays in Mozok")
            return self.async_abort(reason=reason)

        if info.get("api") != API or not info.get("id"):
            return await undo("not_supported")
        data = {
            CONF_HOST: self._host, CONF_PORT: self._port, CONF_CA: self._ca, CONF_TOKEN: token,
            CONF_LEVEL: info.get("level"), CONF_MQTT: bool(info.get("mqtt")),
        }
        await self.async_set_unique_id(info["id"], raise_on_progress=False)
        if self.source == SOURCE_REAUTH:
            if self._get_reauth_entry().unique_id != info["id"]:
                return await undo("another_mozok")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=data)
        if any(entry.unique_id == info["id"] for entry in self._async_current_entries()):
            return await undo("already_configured")
        return self.async_create_entry(title=f"Mozok ({info.get('name') or self._name})", data=data)
