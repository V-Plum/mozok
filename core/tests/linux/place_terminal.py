"""Термінали через службу агентів (AH-321) очима ядра; двічі, як і place_chat.py. `restarted` — друге ядро після першого:
сесія й розмова мають дочекатись його в службі."""
import asyncio
import json
import pathlib
import time


def settle(cond, t=20.0):
    end = time.time() + t
    while time.time() < end and not cond():
        time.sleep(0.05)
    return cond()


async def _type(reg, sid, text, until, wait=20.0):
    """Під'єднатись, набрати рядок і читати, доки не з'явиться `until`."""
    ws, seen = await reg.io(sid), ""
    async with asyncio.timeout(wait):
        async with ws:
            head = json.loads(await ws.recv())
            if text:
                await ws.send(json.dumps({"t": "i", "d": text + "\r"}))
            while until not in seen:
                m = json.loads(await ws.recv())
                seen += m.get("d") or ""
    return head, seen


def typed(reg, sid, text, until):
    try:
        return asyncio.run(_type(reg, sid, text, until))
    except Exception as e:                    # noqa: BLE001 — у звіт перевірки
        return {}, repr(e)


def registry(place, state: pathlib.Path, kit):
    import logging
    from aihome_cc.agent_place.terminals import PlaceRegistry
    reg = PlaceRegistry(logging.getLogger("t"), place, tabs_path=state / "tabs.json", make_ready=kit.make_ready)
    reg.kit = kit
    return reg


def run(place, state: pathlib.Path, kit, secrets: list[str], agent_uid: int, restarted: bool = False) -> list:
    from aihome_cc.agents import AgentError
    out = []
    check = lambda name, cond, detail="": out.append((name, bool(cond), "" if cond else str(detail)[:1500]))
    reg = registry(place, state, kit)
    if restarted:
        tab = next(t for t in reg._tabs if t["provider"] == "shell")
        check("nothing is started again after the core's restart", reg.restore_after_host_start() == 0)
        me = next(s for s in reg.describe()["sessions"] if s["id"] == tab["id"])
        check("the terminal outlived the core", me["alive"] and me["title"] == "Оболонка", me)
        _, tail = typed(reg, tab["id"], "", "MARK-42")
        check("with its output", "MARK-42" in tail, tail)
        for t in list(reg._tabs):
            reg.close(t["id"])
        check("closed tabs are gone", reg.describe()["sessions"] == [])
        return out
    check("the host answers", reg.host_info(), "")
    d = reg.describe()
    check("claude is offered", next(p for p in d["providers"] if p["id"] == "claude")["available"] and d["host"]["ok"] and d["host"]["url"], d["providers"])
    s = reg.open("shell", "Оболонка")
    head, seen = typed(reg, s["id"], "echo MARK-$((6*7)) $(id -u) $PWD; env; echo END-$((1+1))", "END-2")
    check("a shell of the agents' user in their folder", head.get("alive") and f"MARK-42 {agent_uid} {place.work}" in seen.replace("\r\n", "\n"), seen)
    check("with nothing of the core in it", not [x for x in secrets if x in seen] and "MOZOK_OWNER_KEY" not in seen and "MOZOK_AGENT_SOCKET" not in seen, seen)
    c = reg.open("custom", "Команда", command="echo one; echo 'two three'; exit 7", once=True)
    check("a command of one's own, with its exit code", settle(lambda: any(x["id"] == c["id"] and x["exit_code"] == 7 for x in reg._call("/sessions")["sessions"])), reg._call("/sessions"))
    w = reg.open("custom", "Де", command="command -v claude; echo END-$((1+1)); sleep 5", once=True)
    _, seen = typed(reg, w["id"], "", "END-2")
    check("the shell knows where claude is installed", ".local/bin/claude" in seen, seen)
    reg.close(w["id"])
    a = reg.open("claude", "Клод", model="opus")
    _, seen = typed(reg, a["id"], "", "ARGS-END")
    plain = seen.replace("\r", "").replace("\n", "")
    sid = next(t["session"] for t in reg._tabs if t["id"] == a["id"])
    check("claude starts with its own settings and Mozok", all(x in plain for x in ("--session-id " + sid, f"{place.state}/agents/{a['id']}.settings.json", "--plugin-dir " + place.kit_folder, "--model opus", f"{place.state}/agent_chats/{a['id']}.mcp.json")), plain)
    check("its status line reaches the core", settle(lambda: (next(x for x in reg.describe()["sessions"] if x["id"] == a["id"])["status"] or {}).get("context", {}).get("pct") == 12, 10), reg.describe()["sessions"])
    check("and the limits", (reg.limits() or {}).get("items", [{}])[0].get("used") == 34, reg.limits())
    reg.close(a["id"])
    check("a closed one leaves no files", reg.place.ask("terminal_states", tabs=[a["id"]]).get(a["id"]) is None)
    reg.close(c["id"])
    for bad in ({"argv": ["sh"]}, {"argv": ["/bin/sh"], "env": {"LD_PRELOAD": "/x"}}, {"argv": ["/bin/sh"], "cwd": "relative"}):
        try:
            reg._call("/sessions", {"id": "bad", **bad})
            check(f"refused: {bad}", False)
        except AgentError:
            check(f"refused: {bad}", True)
    try:
        reg.launch_jarvis([], {}, "", "x")
        check("no Telegram assistant here", False)
    except AgentError as e:
        check("no Telegram assistant here", "ще недоступний" in str(e))
    return out
