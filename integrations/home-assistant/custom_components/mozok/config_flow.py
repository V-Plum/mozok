"""Pairing: find Mozok (or type its address), compare the key, enter the code from the Mozok window."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_CODE, CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.core import callback
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .client import CannotConnect, Client, MozokError, NotEncrypted, WrongServer, fetch_ca, short_key
from .const import AGENT_ADMINS, AGENT_ALL, AGENT_OFF, API, CONF_AGENT, CONF_CA, CONF_ELSEWHERE, CONF_LEVEL, CONF_VOICE, DEFAULT_PORT, DOMAIN
from .session import session_of

_LOGGER = logging.getLogger(__name__)


class MozokConfigFlow(ConfigFlow, domain=DOMAIN):
    """Every way in ends at the same step: key and code."""

    VERSION = 1

    def __init__(self) -> None:
        self._host, self._port, self._ca, self._name = "", DEFAULT_PORT, "", "Mozok"

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Who may talk to the agent."""
        return MozokOptions()

    async def _reach(self) -> str | None:
        """Read the certificate; returns an error key."""
        try:
            self._ca = await fetch_ca(session_of(self.hass), self._host, self._port)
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
        port = discovery_info.port or DEFAULT_PORT
        hosts = [str(ip) for ip in discovery_info.ip_addresses or [discovery_info.ip_address]]
        if known := await self.async_set_unique_id(uid):
            # Anyone can announce this id, so the address changes only when the one we have does not work and the new
            # one proves the certificate we paired with.
            link = getattr(known, "runtime_data", None)
            if (link is None or not link.connected) and not (known.data[CONF_PORT] == port and known.data[CONF_HOST] in hosts):
                for host in hosts:
                    if await Client(session_of(self.hass), host, port, known.data[CONF_CA]).proves():
                        self.hass.config_entries.async_update_entry(known, data={**known.data, CONF_HOST: host, CONF_PORT: port})
                        break
            return self.async_abort(reason="already_configured")
        error: str | None = "cannot_connect"
        for host in hosts:
            self._host, self._port = host, port
            if (error := await self._reach()) is None:
                break
        if error:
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
            client = Client(session_of(self.hass), self._host, self._port, self._ca, lang=self.hass.config.language)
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
            CONF_LEVEL: info.get("level"), CONF_ELSEWHERE: bool(info.get(CONF_ELSEWHERE)), CONF_VOICE: bool(info.get(CONF_VOICE)),
        }
        await self.async_set_unique_id(info["id"], raise_on_progress=False)
        if self.source == SOURCE_REAUTH:
            if self._get_reauth_entry().unique_id != info["id"]:
                return await undo("another_mozok")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=data)
        if any(entry.unique_id == info["id"] for entry in self._async_current_entries()):
            return await undo("already_configured")
        return self.async_create_entry(title=f"Mozok ({info.get('name') or self._name})", data=data)


class MozokOptions(OptionsFlow):
    """The agent works on the computer of Mozok, so letting it into voice assistants is a separate decision."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Off until someone chooses."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        choose = SelectSelector(SelectSelectorConfig(options=[AGENT_OFF, AGENT_ADMINS, AGENT_ALL], translation_key=CONF_AGENT))
        now = self.config_entry.options.get(CONF_AGENT, AGENT_OFF)
        return self.async_show_form(step_id="init", data_schema=vol.Schema({vol.Required(CONF_AGENT, default=now): choose}))
