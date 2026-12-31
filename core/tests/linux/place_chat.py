"""Розмова через службу агентів (AH-321) очима ядра. Виконується двічі: у test_agent_place.py (один користувач) і в
agent_boundary.py (два справжні). Повертає [(назва, чи так, подробиці)].

`secrets` — мітки, що лежать у стані й оточенні ядра: жодна не має з'явитись у тому, що бачить агент."""
import base64
import json
import logging
import os
import pathlib
import time


def settle(cond, t=20.0):
    end = time.time() + t
    while time.time() < end and not cond():
        time.sleep(0.02)
    return cond()


def run(place, state: pathlib.Path, secrets: list[str], agent_uid: int) -> list:
    from aihome_cc import chats, second_opinion, skills
    from aihome_cc.chat_base import ChatError
    out = []
    check = lambda name, cond, detail="": out.append((name, bool(cond), "" if cond else str(detail)[:1500]))

    def no(fn, *a, **k):
        try:
            fn(*a, **k)
        except (ChatError, OSError) as e:
            return str(e)

    class Conf(dict):
        def set(self, k, v):
            self[k] = v
    kit = skills.AgentKit(Conf(), logging.getLogger("t"), "http://127.0.0.1:8787", is_registered=lambda: False)
    kit.place = place
    reg = chats.ChatRegistry(logging.getLogger("t"), state=state, place=place, reaper=False, ask_wait=0.3)
    reg.kit = kit
    check("claude is found on the agents' side", reg.exe() == "claude", reg.exe())
    check("a folder only the agents see is asked of them", reg.is_folder(place.work) and not reg.is_folder(place.home + "/none"))
    check("a chat in a missing folder is refused", "немає" in (no(reg.create, cwd="/no/such") or ""))
    c = reg.create(title="Проба", cwd=place.work)
    c.send("привіт", "ui", files=[{"name": "нотатка.txt", "type": "text/plain", "data": base64.b64encode("вміст вкладення".encode()).decode()}])
    settle(lambda: not c.busy)
    told = next((e["text"] for e in c.events if e["kind"] == "text"), "")
    check("the agent answers through the service", told, list(c.events)[-3:] + [getattr(c, "_stderr", "")])
    if not told:
        return out
    seen = json.loads(told)
    check("it runs as the agents' user in the chosen folder", seen["uid"] == agent_uid and seen["cwd"] == place.work, seen["uid"])
    check("nothing secret of the core reaches it", not [s for s in secrets if s in told], [k for k, v in seen.items() if any(s in json.dumps(v) for s in secrets)])
    check("nor does the core's environment", not {"MOZOK_OWNER_KEY", "MOZOK_AGENT_SOCKET", "CORE_SECRET", "LISTEN_FDS"} & set(seen["env"]) and seen["env"]["HOME"] == place.home, sorted(seen["env"]))
    ask = seen["mcp"]["mcpServers"]
    check("the one-time key and the agents' token are where its bridges look", ask["mozok_ask"]["env"]["MOZOK_CHAT_KEY"] == c.key and ask["mozok"]["env"]["MOZOK_AGENT_TOKEN_FILE"] == place.token_file and len(seen["token"]) >= 32, ask)
    check("the skills are there", "safety" in seen["skills"], seen["skills"])
    check("the guard works inside its session", seen["guard"] == [2, 0], seen["guard"])
    check("the attachment came as a copy", "вміст вкладення" in seen["files"].values() and any(p in json.dumps(seen["said"], ensure_ascii=False) for p in seen["files"] if "agent_chat_files" in p), list(seen["files"]))
    check("the self-check of the guard runs on their side", place.ask("guard_works") is None)
    # ---- голос (AH-325): порожня тека на боці агентів, і розмову в ній справді можна вести ----
    from types import SimpleNamespace
    from aihome_cc import voice_ask
    v = voice_ask.conversation(SimpleNamespace(chats=reg), "s1", "Кухня", state / "voice_ask")
    v.send("що вдома", "voice:Кухня")
    settle(lambda: not v.busy)
    heard = next((e["text"] for e in v.events if e["kind"] == "text"), "{}")
    check("a question by voice is answered in a folder of its own", json.loads(heard).get("cwd") == place.state + "/voice_ask" and not (state / "voice_ask").exists(), heard or list(v.events)[-3:])
    check("and the next one goes to the same conversation", voice_ask.conversation(SimpleNamespace(chats=reg), "s1", "Кухня", state / "voice_ask") is v)
    # ---- ядро не чіпає шляхів, які назвав агент ----
    opened, real = [], open
    trap = str(state / "trap")
    os.mkfifo(trap)                          # відкрити її на читання — зависнути
    t0 = time.time()
    answer = c.ask("Edit", {"file_path": trap, "old_string": "a", "new_string": "b"}, "t1")
    c.ask("Write", {"file_path": str(state / "api_token"), "content": "x"}, "t2")
    del opened, real
    asked = [e for e in c.events if e["kind"] == "ask"]
    check("a diff is drawn from the call alone; the core opens nothing", time.time() - t0 < 8 and answer["allow"] is False and asked[0]["diff"]["lines"][0] == "@@" and asked[1]["diff"].get("unsure") is True and not asked[1]["diff"]["new"], asked)
    c.meta["errand"] = "e1"
    ways = {p: c.ask("Write", {"file_path": p, "content": "x"}, "t3")["message"] for p in (str(state / "api_token"), place.work + "/../mozok/x", "/etc/passwd")}
    check("an errand outside its folder is refused", all("лише у своїй теці" in m for m in ways.values()), ways)
    place.launcher.path, kept = "/no/such.sock", place.launcher.path
    place._helper.kill(); place._helper.wait(5)
    check("no answer means no", "лише у своїй теці" in c.ask("Write", {"file_path": place.work + "/ok.txt", "content": "x"}, "t4")["message"])
    place.launcher.path = kept
    check("the helper comes back by itself", settle(lambda: place.folder(place.work), 12))
    c.meta.pop("errand")
    import threading
    said, big = [], "x" * 300_000
    crowd = [threading.Thread(target=lambda: said.append(c.ask("Write", {"file_path": place.work + "/ok.txt", "content": big}, "t5")["message"])) for _ in range(48)]
    kept_wait, reg.ask_wait = reg.ask_wait, 3.0
    for t in crowd:
        t.start()
    for t in crowd:
        t.join(30)
    reg.ask_wait = kept_wait
    check("many at once: only so many cards wait", len(said) == 48 and sum("Забагато" in m for m in said) == 36 and c.asking == reg.asking == 0, [m[:20] for m in said])
    kept_attach, place.attach = place.attach, lambda *_: (_ for _ in ()).throw(OSError("ні"))
    before = c.files_bytes()
    check("an attachment that did not get there is a plain refusal", "Вкладення не передано" in (no(c.send, "ще", "ui", files=[{"name": "a.txt", "type": "text/plain", "data": "eA=="}]) or "") and c.files_bytes() == before)
    place.attach = kept_attach
    check("undoing is honest about not being here", "ще недоступне" in (no(c.undo_plan, 1) or ""))
    code, reply, _ = place.run(second_opinion.argv("claude", "sonnet"), "дані", 20)
    got = second_opinion.parse(reply)
    check("the second opinion runs there too, in no project", code == 0 and got["uk"] == f"{agent_uid} /" and got["en"] == "дані", got)
    cid = c.meta["id"]
    reg.close(cid)
    check("closing the chat removes its files there", not place.ask("folder", path=f"{place.state}/agent_chat_files/{cid}"))
    check("the core still has no claude of its own", __import__("aihome_cc.agent_cli", fromlist=["x"]).claude_exe() is None)
    return out
