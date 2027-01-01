"""The whole way: pairing, entities, goodbye and silence, revoking, the agent."""

from __future__ import annotations

import asyncio
from ipaddress import ip_address
import json
import pathlib
import socket
import time

import aiohttp
from conftest import FakeMozok, until
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mozok import config_flow, coordinator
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
    monkeypatch.setattr(coordinator, "REFUSED_RETRY", (0.05,))
    assert await async_setup_component(hass, "homeassistant", {})


def entry_for(server: FakeMozok, options=None, **data) -> MockConfigEntry:
    server.keys.add("key")
    return MockConfigEntry(domain=DOMAIN, title="Mozok (srv)", unique_id=server.uid, data={
        "host": "127.0.0.1", "port": server.port, "ca": server.ca, "token": "key", "level": server.level, "state_elsewhere": server.elsewhere, "voice": server.voice, **data}, options=options or {})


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


async def test_key_in_two_halves(hass, mozok) -> None:
    """The cookie alone is not enough: every request and the live channel bring the second half too."""
    mozok.halves = True
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"host": "127.0.0.1", "port": mozok.port})
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "123456"})
    assert flow["type"] is FlowResultType.CREATE_ENTRY and flow["data"]["token"] == "key1:half-key1"
    await until(lambda: flow["result"].runtime_data.connected)
    assert "half" not in "".join(c or "" for c in mozok.cookies)
    await hass.config_entries.async_remove(flow["result"].entry_id)
    assert mozok.keys == set()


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


async def test_discovery_leaves_a_working_address_alone(hass, mozok) -> None:
    entry = await setup(hass, entry_for(mozok))
    info = found(mozok)
    info.port = 1
    await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=info)
    assert entry.data["port"] == mozok.port and entry.runtime_data.connected


async def test_announced_before_the_old_address_dies(hass, mozok) -> None:
    """The computer got another address: Mozok says so while Home Assistant still thinks the old connection lives."""
    entry = await setup(hass, entry_for(mozok))
    old = mozok.runner, list(mozok.sockets)
    mozok.sockets.clear()
    await mozok.start()  # the same Mozok at a new address
    await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=found(mozok))
    forged = found(mozok)
    forged.port = 1  # announced later than the real one, and nobody is there
    await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=forged)
    assert entry.data["port"] != mozok.port and entry.runtime_data.connected
    for ws in old[1]:
        await ws.close(code=1001)
    await old[0].cleanup()
    await until(lambda: entry.data["port"] == mozok.port and entry.runtime_data.connected)
    assert not hass.config_entries.flow.async_progress()


async def test_forged_announcement(hass, mozok, tmp_path) -> None:
    """Someone announces our id while Mozok is off: the address stays, no request to pair again, no key sent."""
    entry = entry_for(mozok)
    port = mozok.port
    await mozok.stop()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    (tmp_path / "other").mkdir()
    other = FakeMozok(tmp_path / "other")
    await other.start()
    await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=found(other))
    assert entry.data["port"] == port and not hass.config_entries.flow.async_progress() and not any(other.cookies)
    await other.stop()
    await mozok.start(port)
    await until(lambda: entry.runtime_data.connected)


async def test_discovery_tries_every_address(hass, mozok, monkeypatch) -> None:
    real = config_flow.fetch_ca

    async def fetch(session, host, port):
        if host != "127.0.0.1":
            raise config_flow.CannotConnect("no answer")
        return await real(session, host, port)

    monkeypatch.setattr(config_flow, "fetch_ca", fetch)
    info = found(mozok)
    info.ip_address, info.ip_addresses = ip_address("172.20.0.1"), [ip_address("172.20.0.1"), ip_address("127.0.0.1")]
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_ZEROCONF}, data=info)
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "123456"})
    assert flow["data"]["host"] == "127.0.0.1"


async def test_the_key_never_goes_to_another_server(hass, mozok, tmp_path, monkeypatch) -> None:
    """Paired by name; then another server answers at that name, and the person starts pairing again."""

    async def here(_self, host, port, traces=None):
        return [{"hostname": host, "host": "127.0.0.1", "port": port, "family": socket.AF_INET, "proto": 0, "flags": 0}]

    monkeypatch.setattr(aiohttp.TCPConnector, "_resolve_host", here)
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"host": "localhost", "port": mozok.port})
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "123456"})
    entry = flow["result"]
    await until(lambda: entry.runtime_data.connected)
    port = mozok.port
    await mozok.stop()
    (tmp_path / "other").mkdir()
    other = FakeMozok(tmp_path / "other")
    await other.start(port)
    await until(lambda: hass.config_entries.flow.async_progress())
    flow = await hass.config_entries.flow.async_configure(hass.config_entries.flow.async_progress()[0]["flow_id"], {})
    assert flow["step_id"] == "pair" and flow["description_placeholders"]["key"] == short_key(other.ca)
    assert other.cookies and not any(other.cookies)
    await other.stop()
    await mozok.start(port)


async def test_entities(hass, mozok) -> None:
    entry = await setup(hass, entry_for(mozok))
    assert (value(hass, "state"), value(hass, "problems"), value(hass, "waiting"), value(hass, "quiet")) == ("running", "1", "1", "off")
    mozok.problems = []
    await mozok.push()
    await until(lambda: value(hass, "problems") == "0")
    switch = next(r.entity_id for r in er.async_get(hass).entities.values() if r.domain == "switch")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert mozok.calls[-1] == ("mute", {"minutes": 0}) and value(hass, "quiet") == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    assert mozok.calls[-1] == ("mute", {"minutes": None}) and value(hass, "quiet") == "off"
    mozok.muted = True
    await mozok.push()
    await until(lambda: value(hass, "quiet") == "on")
    mozok.keys.clear()
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_no_duplicates_and_no_extra_rights(hass, mozok) -> None:
    entry = await setup(hass, entry_for(mozok))
    mozok.elsewhere = None  # not known yet: nothing changes
    await mozok.push()
    await hass.async_block_till_done()
    assert value(hass, "state") == "running" and entry.data["state_elsewhere"] is False
    mozok.elsewhere, mozok.level = True, "view"
    await mozok.push()
    await until(lambda: value(hass, "state") is None and entry.data["state_elsewhere"] is True and value(hass, "waiting") == "1")
    left = {r.unique_id.rsplit("_", 1)[1] for r in er.async_get(hass).entities.values() if r.platform == DOMAIN}
    assert left == {"waiting", "problems"}


def issue(hass, entry):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"gone_{entry.entry_id}")


async def test_gone_and_back(hass, mozok, monkeypatch) -> None:
    entry = await setup(hass, entry_for(mozok))
    link, port = entry.runtime_data, mozok.port
    await mozok.stop()
    await until(lambda: value(hass, "problems") == "unavailable")
    link.check()
    assert value(hass, "state") == "running"  # a short break is not an alarm
    monkeypatch.setattr(coordinator, "LOST_AFTER", 0)
    link.check()
    assert value(hass, "state") == "lost" and issue(hass, entry) is None  # not yet
    monkeypatch.setattr(coordinator, "GONE_AFTER", 0)
    link.check()
    assert issue(hass, entry) is not None
    await mozok.start(port)
    await until(lambda: value(hass, "state") == "running")
    assert issue(hass, entry) is None


async def test_starting_is_not_lost(hass, mozok) -> None:
    """A restart or a reload does not pass through "lost"."""
    seen = []
    hass.bus.async_listen("state_changed", lambda event: seen.append(event.data["new_state"].state if event.data["new_state"] else None))
    entry = await setup(hass, entry_for(mozok))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await until(lambda: entry.runtime_data.connected)
    await hass.async_block_till_done()
    assert "lost" not in seen and value(hass, "state") == "running"


@pytest.mark.parametrize("word", ["stopped", "access_off"])
async def test_switched_off_on_purpose(hass, mozok, monkeypatch, hass_storage, word) -> None:
    entry = await setup(hass, entry_for(mozok))
    monkeypatch.setattr(coordinator, "LOST_AFTER", 0)
    monkeypatch.setattr(coordinator, "GONE_AFTER", 0)
    await mozok.stop(word)
    await until(lambda: value(hass, "state") == word and not entry.runtime_data.connected)
    entry.runtime_data.check()
    assert issue(hass, entry) is None
    # Home Assistant restarts while Mozok is still off: still on purpose.
    await until(lambda: hass_storage.get(f"{DOMAIN}.{entry.entry_id}", {}).get("data") == {"life": word})
    assert await hass.config_entries.async_reload(entry.entry_id)
    entry.runtime_data.check()
    assert value(hass, "state") == word and issue(hass, entry) is None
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
    assert mozok.keys == {entry.data["token"]}


async def test_pairing_again_drops_the_old_key(hass, mozok) -> None:
    """A new certificate does not revoke the old key: the integration does, and reloads once."""
    entry = await setup(hass, entry_for(mozok))
    loads = []
    hass.config_entries.async_update_entry(entry, data=dict(entry.data))
    entry.async_start_reauth(hass)
    await hass.async_block_till_done()
    flow = hass.config_entries.flow.async_progress()[0]
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    first = entry.runtime_data
    entry.async_on_state_change(lambda: loads.append(entry.state.value))
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "123456"})
    assert flow["reason"] == "reauth_successful"
    await until(lambda: entry.runtime_data is not first and entry.runtime_data.connected)
    await hass.async_block_till_done()
    assert mozok.keys == {"key1"} and entry.data["token"] == "key1" and loads.count("loaded") == 1


async def test_nothing_left_after_removal(hass, mozok, hass_storage) -> None:
    entry = await setup(hass, entry_for(mozok))
    await hass.config_entries.async_remove(entry.entry_id)
    await asyncio.sleep(1.2)  # longer than the delayed write
    assert not [key for key in hass_storage if key.startswith(f"{DOMAIN}.")]


async def test_a_refusal_that_passes(hass, mozok, monkeypatch) -> None:
    """Closed with "not paired" once, the key is still good: back without a person, and silence is noticed again."""
    entry = await setup(hass, entry_for(mozok))
    link, port = entry.runtime_data, mozok.port
    mozok.keys.clear()
    for ws in mozok.sockets:
        await ws.close(code=4401)
    await until(lambda: hass.config_entries.flow.async_progress())
    assert value(hass, "state") == "unknown"
    mozok.keys.add("key")
    await until(lambda: link.connected)
    assert not hass.config_entries.flow.async_progress()
    await mozok.stop()
    await until(lambda: not link.connected)
    monkeypatch.setattr(coordinator, "GONE_AFTER", 0)
    link.check()
    assert issue(hass, entry) is not None
    await mozok.start(port)


async def test_another_certificate(hass, mozok, tmp_path, monkeypatch) -> None:
    """Something else answers at the address: it gets no key."""
    folder = tmp_path / "other"
    folder.mkdir()
    entry = entry_for(mozok, ca=FakeMozok(folder).ca)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await until(lambda: hass.config_entries.flow.async_progress())
    assert mozok.sockets == [] and not entry.runtime_data.connected and not any(mozok.cookies)
    entry.runtime_data._quiet_since = time.monotonic() - coordinator.GONE_AFTER
    entry.runtime_data.check()
    assert issue(hass, entry) is not None  # whoever answers there is not our Mozok: it is still silent


async def test_agent(hass, mozok) -> None:
    assert await async_setup_component(hass, "conversation", {})
    entry = await setup(hass, entry_for(mozok))
    assert value(hass, "agent", "conversation") is None  # off until someone chooses

    async def choose(who):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(flow["flow_id"], {"agent": who})
        await hass.async_block_till_done()
        await until(lambda: entry.runtime_data.connected)

    await choose("admins")
    agent = next(r.entity_id for r in er.async_get(hass).entities.values() if r.domain == "conversation" and r.platform == DOMAIN)
    admin = await hass.auth.async_create_user("Olha", group_ids=["system-admin"])
    guest = await hass.auth.async_create_user("Guest", group_ids=["system-users"])

    async def ask(text, language="en", user=None):
        return await conversation.async_converse(hass, text, None, Context(user_id=user.id if user else None), agent_id=agent, language=language)

    for who in (guest, None):  # a voice device has no user
        got = await ask("How warm is it?", user=who)
        assert got.response.error_code and "administrators" in got.response.speech["plain"]["speech"]
    assert not [c for c in mozok.calls if c[0] == "ask"]
    await ask("How warm is it?", user=admin)
    assert mozok.calls[-1] == ("ask", {"text": "How warm is it?", "device": "Olha, Home Assistant", "speak": False})
    await choose("everyone")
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
    await until(lambda: entry.runtime_data.connected)
    mozok.voice = False  # turned off in Mozok: no agent that would only refuse
    await mozok.push()
    await until(lambda: value(hass, "agent", "conversation") is None and entry.data["voice"] is False)


async def test_questions_only(hass, mozok) -> None:
    """The level Questions: the agent and the sensors, no switch."""
    assert await async_setup_component(hass, "conversation", {})
    mozok.level = "ask"
    entry = await setup(hass, entry_for(mozok, options={"agent": "everyone"}, level="ask"))
    left = {r.unique_id.rsplit("_", 1)[1] for r in er.async_get(hass).entities.values() if r.platform == DOMAIN}
    assert left == {"state", "waiting", "problems", "agent"}
    agent = next(r.entity_id for r in er.async_get(hass).entities.values() if r.domain == "conversation" and r.platform == DOMAIN)
    got = await conversation.async_converse(hass, "How warm is it?", None, Context(), agent_id=agent, language="en")
    assert got.response.speech["plain"]["speech"] == "It is warm."
    assert offer(hass, entry) is None


def offer(hass, entry):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"full_level_{entry.entry_id}")


async def test_offer_of_the_smaller_level(hass, mozok) -> None:
    mozok.extra = {}  # an older Mozok has nothing to offer
    entry = await setup(hass, entry_for(mozok))
    assert offer(hass, entry) is None
    mozok.extra = {"ask_level": True}
    await mozok.push()
    await until(lambda: offer(hass, entry) is not None)
    ir.async_ignore_issue(hass, DOMAIN, f"full_level_{entry.entry_id}", True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await until(lambda: entry.runtime_data.connected)
    assert offer(hass, entry).dismissed_version  # the person said no: a reload does not ask again
    assert value(hass, "quiet") == "off" and entry.data["level"] == "full"  # nothing changes by itself
    mozok.level = "ask"
    await mozok.push()
    await until(lambda: offer(hass, entry) is None and entry.data["level"] == "ask" and value(hass, "quiet") is None)
    mozok.level = "full"
    await mozok.push()
    await until(lambda: offer(hass, entry) is not None)
    assert await hass.config_entries.async_remove(entry.entry_id)
    assert offer(hass, entry) is None


def test_texts() -> None:
    """Every text exists in both languages."""
    folder = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "mozok"

    def keys(node, at=""):
        return {at} if not isinstance(node, dict) else set().union(*(keys(v, f"{at}/{k}") for k, v in node.items()))

    en, uk, base = (json.loads((folder / p).read_text(encoding="utf-8")) for p in ("translations/en.json", "translations/uk.json", "strings.json"))
    assert en == base and keys(en) == keys(uk)
