"""The whole way: pairing, entities, goodbye and silence, revoking, the agent."""

from __future__ import annotations

from ipaddress import ip_address
import json
import pathlib

from conftest import FakeMozok, until
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mozok import coordinator
from custom_components.mozok.client import short_key
from custom_components.mozok.const import DOMAIN
from homeassistant.components import conversation
from homeassistant.config_entries import SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.core import Context
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.setup import async_setup_component


@pytest.fixture(autouse=True)
async def _quick(hass, monkeypatch):
    monkeypatch.setattr(coordinator, "RETRY", (0.05,))
    assert await async_setup_component(hass, "homeassistant", {})


def entry_for(server: FakeMozok, **data) -> MockConfigEntry:
    server.keys.add("key")
    return MockConfigEntry(domain=DOMAIN, title="Mozok (srv)", unique_id=server.uid, data={
        "host": "127.0.0.1", "port": server.port, "ca": server.ca, "token": "key", "level": server.level, "mqtt": server.mqtt, **data})


async def setup(hass, entry) -> MockConfigEntry:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(lambda: entry.runtime_data.connected)
    await hass.async_block_till_done()
    return entry


def value(hass, key: str, domain: str = "sensor"):
    row = next((r for r in er.async_get(hass).entities.values() if r.platform == DOMAIN and r.unique_id.endswith("_" + key)), None)
    state = hass.states.get(row.entity_id) if row else None
    return state.state if state else None


async def test_pairing_by_address(hass, mozok) -> None:
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"host": "127.0.0.1", "port": mozok.port})
    assert flow["step_id"] == "pair" and flow["description_placeholders"]["key"] == short_key(mozok.ca)
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "000000"})
    assert flow["errors"] == {"base": "refused"} and flow["description_placeholders"]["error"] == "The code is wrong."
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "123 456"})
    assert flow["type"] is FlowResultType.CREATE_ENTRY and flow["result"].unique_id == mozok.uid and flow["data"]["token"] == "key1"
    await until(lambda: flow["result"].runtime_data.connected)
    # The same Mozok again: refused, and no spare device is left behind.
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    again = await hass.config_entries.flow.async_configure(again["flow_id"], {"host": "127.0.0.1", "port": mozok.port})
    again = await hass.config_entries.flow.async_configure(again["flow_id"], {"code": "123456"})
    assert again["reason"] == "already_configured" and mozok.keys == {"key1"}
    # Removing the entry forgets the device in Mozok too.
    await hass.config_entries.async_remove(flow["result"].entry_id)
    assert mozok.keys == set()


async def test_nobody_there(hass, mozok) -> None:
    await mozok.stop()
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"host": "127.0.0.1", "port": mozok.port})
    assert flow["errors"] == {"base": "cannot_connect"}
    await mozok.start()


async def test_incompatible(hass, mozok) -> None:
    mozok.api = 2
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"host": "127.0.0.1", "port": mozok.port})
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "123456"})
    assert flow["reason"] == "not_supported" and mozok.keys == set()


def found(server: FakeMozok) -> ZeroconfServiceInfo:
    return ZeroconfServiceInfo(ip_address=ip_address("127.0.0.1"), ip_addresses=[ip_address("127.0.0.1")], port=server.port, hostname="x.local.",
                               type="_mozok._tcp.local.", name="Mozok srv._mozok._tcp.local.", properties={"id": server.uid, "name": "srv", "api": "1"})


async def test_discovery(hass, mozok) -> None:
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=found(mozok))
    assert flow["step_id"] == "pair"
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "123456"})
    assert flow["type"] is FlowResultType.CREATE_ENTRY


async def test_discovery_follows_the_address(hass, mozok) -> None:
    entry = entry_for(mozok, port=1)
    entry.add_to_hass(hass)
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=found(mozok))
    assert flow["reason"] == "already_configured" and entry.data["port"] == mozok.port


async def test_entities(hass, mozok) -> None:
    entry = await setup(hass, entry_for(mozok))
    assert (value(hass, "state"), value(hass, "problems"), value(hass, "waiting"), value(hass, "notifications")) == ("running", "1", "1", "on")
    mozok.problems = []
    await mozok.push()
    await until(lambda: value(hass, "problems") == "0")
    switch = next(r.entity_id for r in er.async_get(hass).entities.values() if r.domain == "switch")
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    assert mozok.calls[-1] == ("mute", {"minutes": 0}) and value(hass, "notifications") == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert mozok.calls[-1] == ("mute", {"minutes": None}) and value(hass, "notifications") == "on"
    mozok.muted = True
    await mozok.push()
    await until(lambda: value(hass, "notifications") == "off")
    mozok.keys.clear()
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_no_duplicates_with_mqtt_and_no_extra_rights(hass, mozok) -> None:
    entry = await setup(hass, entry_for(mozok))
    mozok.mqtt, mozok.level = True, "view"
    await mozok.push()
    await until(lambda: value(hass, "state") is None and entry.data["mqtt"] is True and value(hass, "waiting") == "1")
    left = {r.unique_id.rsplit("_", 1)[1] for r in er.async_get(hass).entities.values() if r.platform == DOMAIN}
    assert left == {"waiting"}


def issue(hass, entry):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"gone_{entry.entry_id}")


async def test_gone_and_back(hass, mozok, monkeypatch) -> None:
    entry = await setup(hass, entry_for(mozok))
    link, port = entry.runtime_data, mozok.port
    await mozok.stop()
    await until(lambda: value(hass, "state") == "lost")
    assert value(hass, "problems") == "unavailable"
    link.check()
    assert issue(hass, entry) is None  # not yet
    monkeypatch.setattr(coordinator, "GONE_AFTER", 0)
    link.check()
    assert issue(hass, entry) is not None
    await mozok.start(port)
    await until(lambda: value(hass, "state") == "running")
    assert issue(hass, entry) is None


async def test_switched_off_on_purpose(hass, mozok, monkeypatch, hass_storage) -> None:
    entry = await setup(hass, entry_for(mozok))
    monkeypatch.setattr(coordinator, "GONE_AFTER", 0)
    await mozok.stop("stopped")
    await until(lambda: value(hass, "state") == "stopped" and not entry.runtime_data.connected)
    entry.runtime_data.check()
    assert issue(hass, entry) is None
    # Home Assistant restarts while Mozok is still off: still on purpose.
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {"version": 1, "data": {"life": "stopped"}}
    assert await hass.config_entries.async_reload(entry.entry_id)
    entry.runtime_data.check()
    assert value(hass, "state") == "stopped" and issue(hass, entry) is None
    await mozok.start(mozok.port)


async def test_promised_to_return(hass, mozok, monkeypatch) -> None:
    entry = await setup(hass, entry_for(mozok))
    await mozok.stop("restarting")
    await until(lambda: value(hass, "state") == "restarting" and not entry.runtime_data.connected)
    monkeypatch.setattr(coordinator, "GONE_AFTER", 0)
    entry.runtime_data.check()
    assert value(hass, "state") == "lost" and issue(hass, entry) is not None
    await mozok.start(mozok.port)


async def test_revoked(hass, mozok, monkeypatch) -> None:
    entry = await setup(hass, entry_for(mozok))
    monkeypatch.setattr(coordinator, "GONE_AFTER", 0)
    mozok.keys.clear()
    for ws in mozok.sockets:
        await ws.close(code=4401)
    await until(lambda: hass.config_entries.flow.async_progress())
    flow = hass.config_entries.flow.async_progress()[0]
    assert flow["context"]["source"] == "reauth"
    entry.runtime_data.check()
    assert issue(hass, entry) is None  # Mozok is alive, it just does not know us
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    assert flow["step_id"] == "pair"
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "123456"})
    assert flow["reason"] == "reauth_successful"
    await until(lambda: entry.runtime_data.connected)


async def test_another_certificate(hass, mozok, tmp_path) -> None:
    """Something else answers at the address: it gets no key."""
    folder = tmp_path / "other"
    folder.mkdir()
    entry = entry_for(mozok, ca=FakeMozok(folder).ca)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await until(lambda: hass.config_entries.flow.async_progress())
    assert mozok.sockets == [] and not entry.runtime_data.connected


async def test_agent(hass, mozok) -> None:
    assert await async_setup_component(hass, "conversation", {})
    await setup(hass, entry_for(mozok))
    agent = next(r.entity_id for r in er.async_get(hass).entities.values() if r.domain == "conversation" and r.platform == DOMAIN)

    async def ask(text, language="en"):
        return await conversation.async_converse(hass, text, None, Context(), agent_id=agent, language=language)

    got = await ask("How warm is it?")
    assert got.response.speech["plain"]["speech"] == "It is warm."
    assert mozok.calls[-1] == ("ask", {"text": "How warm is it?", "device": "Home Assistant", "speak": False})
    mozok.turn = {"state": "failed", "reply": "", "error": "The agent asks for approval."}
    got = await ask("Open")
    assert got.response.error_code and got.response.speech["plain"]["speech"] == "The agent asks for approval."
    port = mozok.port
    await mozok.stop()
    assert "не відповідає" in (await ask("?", "uk")).response.speech["plain"]["speech"]
    await mozok.start(port)


def test_texts() -> None:
    """Every text exists in both languages."""
    folder = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "mozok"

    def keys(node, at=""):
        return {at} if not isinstance(node, dict) else set().union(*(keys(v, f"{at}/{k}") for k, v in node.items()))

    en, uk, base = (json.loads((folder / p).read_text(encoding="utf-8")) for p in ("translations/en.json", "translations/uk.json", "strings.json"))
    assert en == base and keys(en) == keys(uk)
