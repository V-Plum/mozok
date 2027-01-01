"""Сторінки власника про файли агентів (AH-329): пам'ять, сервери MCP, скасування правок, підказки файлів, номери рядків.

Виконується двічі, як і place_chat.py: у test_agent_place.py (один користувач) і в agent_boundary.py (два справжні). Усе, що стосується файлів
агентів, робиться через службу: ядро під справжнім окремим користувачем сам туди не дістане."""
import json
import logging
import pathlib
import sys
import threading
import time
from types import SimpleNamespace

from place_chat import settle

SECRET = "mcp-value-5d1c"


def run(place, state: pathlib.Path) -> list:
    from aihome_cc import chats, difftext, mentions, turn_undo
    from aihome_cc.agent_memory import Changed, MemoryError_
    from aihome_cc.agent_place import files, mcp, memory, undo
    from aihome_cc.agent_place import place as P
    from aihome_cc.chat_base import ChatError
    from aihome_cc.mcp_servers import McpError
    out = []
    check = lambda name, cond, detail="": out.append((name, bool(cond), "" if cond else str(detail)[:1500]))      # noqa: E731

    def no(kind, fn, *a, **k):
        try:
            return f"не відмовлено: {fn(*a, **k)!r}" and ""
        except kind as e:
            return str(e)

    def there(code: str, *args: str) -> str:
        """Крок «агента»: код його користувачем."""
        c, o, e = place.run([sys.executable, "-X", "utf8", "-c", code, *args], "", 30)
        assert c == 0, e
        return o.strip()
    write = lambda path, text: there("import os, sys\nos.makedirs(os.path.dirname(sys.argv[1]), exist_ok=True)\nopen(sys.argv[1], 'w', encoding='utf-8').write(sys.argv[2])", path, text)      # noqa: E731
    read = lambda path: there("import os, sys\nprint(open(sys.argv[1], encoding='utf-8').read() if os.path.exists(sys.argv[1]) else 'немає')", path)      # noqa: E731

    # ---- пам'ять ----
    folder = there("import os, sys\nfrom aihome_cc import agent_memory as m\nprint(m.slug(m.project_root(sys.argv[1])))".replace("import os, sys", f"import os, sys\nsys.path.insert(0, {str(P._code())!r})"), place.work)
    base = f"{place.home}/.claude/projects/{folder}/memory"
    write(f"{base}/door.md", "---\nname: door\ndescription: про двері\ntype: project\n---\n\nДвері скриплять 🚪\n")
    write(f"{base}/MEMORY.md", "# Memory\n\n- [Двері](door.md) — скриплять\n")
    mem = memory.PlaceMemory(place, lambda: [place.work])
    got = mem.describe()
    check("memory: the agents' records are shown", [(i["title"], i["type"], "🚪" in i["text"]) for i in got["items"]] == [("Двері", "project", True)] and got["place"] == folder, got)
    one = mem.read(folder, "door.md")
    saved = mem.save(folder, "door.md", one["sha"], "Двері змащено", title="Двері")
    check("memory: a record is corrected on their side", "змащено" in read(f"{base}/door.md") and saved["previous"]["body"].startswith("Двері скриплять"), saved)
    check("memory: an old version is not accepted", "Агент змінив" in no(Changed, mem.save, folder, "door.md", one["sha"], "x"))
    gone = mem.delete(folder, "door.md", saved["sha"])
    check("memory: deleted", read(f"{base}/door.md") == "немає" and mem.describe()["removed"][0]["file"] == "door.md")
    check("memory: and brought back", mem.restore(gone["id"])["file"] == "door.md" and "змащено" in read(f"{base}/door.md"))
    check("memory: nothing outside it", no(MemoryError_, mem.read, folder, "../../x.md") and no(MemoryError_, mem.read, "other", "door.md"))

    # ---- сервери MCP ----
    reg = mcp.PlaceMcp(logging.getLogger("t"), place)
    reg.add({"name": "lamp", "transport": "stdio", "command": "$HOME/bin/lamp", "args": ["-v", "--token", SECRET], "env": {"KEY": SECRET}})
    conf = json.loads(read(place.home + "/.claude.json"))["mcpServers"]["lamp"]
    check("mcp: added through their claude, with their own variables", conf["command"] == place.home + "/bin/lamp" and conf["env"] == {"KEY": SECRET}, conf)
    row = reg.list(True)["servers"][0]
    check("mcp: the page gets names, never values", row["env"] == ["KEY"] and row["args_hidden"] and row["state"] == "ok" and row["editable"] and not row["can_login"] and SECRET not in json.dumps(reg.quick()) + repr(vars(reg)), row)
    check("mcp: the same name twice is refused", "уже є" in no(McpError, reg.free, "lamp") and no(McpError, reg.add, {"name": "lamp", "command": "x"}))
    reg.update("lamp", {"transport": "stdio", "command": "/bin/true", "env": {"KEY": "", "MORE": "1"}})
    conf = json.loads(read(place.home + "/.claude.json"))["mcpServers"]["lamp"]
    check("mcp: a change keeps the values nobody typed again", conf["env"] == {"KEY": SECRET, "MORE": "1"} and conf["command"] == "/bin/true" and SECRET in conf["args"], conf)
    said = no(McpError, reg.update, "lamp", {"transport": "stdio", "command": "/refuse-me", "env": {"KEY": ""}})
    check("mcp: a change claude refused leaves the server as it was", said and json.loads(read(place.home + "/.claude.json"))["mcpServers"]["lamp"] == conf, said)
    mcp.CHANGE, usual = 8.0, mcp.CHANGE       # обрив між «прибрати» і «додати»: служба вбиває процес посеред заміни
    changed, left = reg._changed, []

    def cut(name):                           # мить після обриву, до першого прохання, яке все повертає
        left.extend([read(place.state + "/mcp_change.json"), read(place.home + "/.claude.json")])
        changed(name)
    reg._changed = cut
    said = no(McpError, reg.update, "lamp", {"transport": "stdio", "command": "/hang-here", "env": {"KEY": ""}})
    mcp.CHANGE, reg._changed = usual, changed
    check("mcp: (the change was cut after the old entry was gone)", left[0] != "немає" and json.loads(left[0])["old"] == conf and "lamp" not in json.loads(left[1])["mcpServers"], said)
    check("mcp: a change cut in the middle does not lose the server", "не договорила" in said and [x["name"] for x in reg.quick()["servers"]] == ["lamp"]
          and json.loads(read(place.home + "/.claude.json"))["mcpServers"]["lamp"] == conf and read(place.state + "/mcp_change.json") == "немає", said)
    servers = reg._servers

    def late(act, wait):
        rows = servers(act, wait)
        if act == "list":                    # доки сервери відповідали, власник вилучив lamp
            reg._servers = servers
            reg.remove("lamp")
        return rows
    reg._servers = late
    shown = reg.list(True)["servers"]
    check("mcp: a slow list does not bring a removed server back", shown == [] and reg.quick()["servers"] == [], shown)
    reg.add({"name": "lamp", "transport": "stdio", "command": "/bin/true"})
    with reg._lock:
        t0, seen = time.time(), []
        asks = threading.Thread(target=lambda: seen.append(reg.quick()))
        asks.start()
        asks.join(10)
    check("mcp: the page does not wait for a change", seen and time.time() - t0 < 5, time.time() - t0)
    check("mcp: no sign-in from here", "окремим користувачем" in no(McpError, reg.login, "lamp"))
    reg.remove("lamp")
    check("mcp: removed", reg.quick()["servers"] == [] and "lamp" not in read(place.home + "/.claude.json"))

    # ---- підказки через @ ----
    write(place.work + "/src/лампа.py", "x = 1\n")
    write(place.work + "/src/token.txt", "x")
    names = files.names(place, place.work)
    check("@: names from their folder, without secrets", "src/лампа.py" in names and not [n for n in names if "token" in n], names)
    got = mentions.search("лампа", place.work, names=lambda cwd: files.names(place, cwd))
    check("@: and the hint finds them", "src/лампа.py" in [i["id"] for i in got["items"]] or settle(lambda: mentions.search("лампа", place.work)["items"], 10), got)
    liar = SimpleNamespace(once=lambda *a, **k: ["ok.py", "../x", "/etc/passwd", "a/../b", ".ssh/id", "a\u202eb.py", "x\ny", "keys/a", "src/secret.txt", 5, "ssh/x", ""])
    check("@: a lying service cannot slip other names in", files.names(liar, "/x") == ["ok.py"], files.names(liar, "/x"))

    # ---- номери рядків ----
    path = place.work + "/long.txt"
    write(path, "a\nb\nc\nold\nd\nold\n")
    look = lambda name, data, cwd: files.spots(place, name, data, cwd)      # noqa: E731
    d = difftext.for_tool("MultiEdit", {"file_path": path, "edits": [{"old_string": "old", "new_string": "new"}, {"old_string": "new\nd", "new_string": "D", "replace_all": True}]}, place.work, look)
    check("a diff has its line numbers", [x for x in d["lines"] if x.startswith("@@")] == ["@@ -4 +4 @@", "@@ -4 +4 @@"] and d["everywhere"] == 0, d)
    w = difftext.for_tool("Write", {"file_path": path, "content": "x"}, place.work, look)
    n = difftext.for_tool("Write", {"file_path": place.work + "/none", "content": "x"}, place.work, look)
    check("a file that is there is called so; one that is not stays unsure", w.get("replaces") is True and n.get("unsure") is True and not n["new"], (w, n))
    edit = {"file_path": "/x", "old_string": "a", "new_string": "b"}
    for said in ({"at": [-1]}, {"at": [True]}, {"at": [1, 2]}, {"at": ["1"]}, {"at": [10 ** 9]}, [1], None, {"at": [None], "times": [7]}):
        d = difftext.for_tool("Edit", dict(edit, replace_all=True), "", lambda *a, r=said: files.spots(SimpleNamespace(aside=SimpleNamespace(ask=lambda *b, **k: r)), *a))
        check(f"a wrong place «{said}» is no place", d["lines"][0] == "@@" and d["everywhere"] == 0, d)

    # ---- завислий показ не зупиняє запобіжника ----
    place.aside._helper and place.aside._helper.kill()
    place.aside._helper, python = place.aside.launcher.popen(["/bin/sleep", "60"]), place.aside._python
    place.aside._python, t0 = "/bin/false", time.time()
    slow = threading.Thread(target=look, args=("Edit", edit, ""))
    slow.start()
    time.sleep(0.3)
    refused = place.refusal("Write", {"file_path": "/etc/x", "content": ""}, place.work)
    check("a stuck look at a file does not hold up the guard", "лише у своїй теці" in refused and time.time() - t0 < 3 and place.folder("/"), (refused, time.time() - t0))
    slow.join(10)
    check("and ends by itself", not slow.is_alive() and place.folder("/"))
    place.aside._python, place.aside._down_until = python, -1e9

    # ---- скасування правок ходу ----
    chat = chats.ChatRegistry(logging.getLogger("t"), state=state, place=place, reaper=False, ask_wait=0.3)
    chat.kit = None
    c = chat.create(title="Правки", cwd=place.work)
    old, new, odd = place.work + "/old.txt", place.work + "/new.txt", place.work + "/odd.txt"
    write(old, "було")
    write(odd, "було")
    c.send("EDIT " + json.dumps({old: "стало", new: "створено", odd: "стало"}), "ui")
    settle(lambda: not c.busy)
    seq = next(e["seq"] for e in c.events if e["kind"] == "user")
    write(odd, "людина")
    plan = c.undo_plan(seq)
    does = {f["path"]: (f["do"], f.get("reason", "")) for f in plan["files"]}
    check("undo: the list tells what will happen", does == {old: ("restore", ""), new: ("delete", ""), odd: ("none", turn_undo.WHY["changed"])} and plan["kept_in"].startswith(place.state), (plan, list(c.events)[-3:]))
    check("undo: another list is not carried out", "файли змінились" in no(ChatError, c.undo, seq, "ui", "0" * 32) and read(old) == "стало")
    done = c.undo(seq, "ui", plan["plan"])
    check("undo: done on their side", (read(old), read(new), read(odd)) == ("було", "немає", "людина") and done["restored"] == [old] and "undo" in [e["kind"] for e in c.events], done)
    check("undo: the version from before it is kept", "стало" in there("import glob, sys\nprint([open(p, encoding='utf-8').read() for p in glob.glob(sys.argv[1] + '/*.now')])", done["kept"]))
    chat.ask_wait, last = 20, None
    told = []
    card = threading.Thread(target=lambda: told.append(c.ask("Edit", {"file_path": old, "old_string": "було", "new_string": "x"}, "k1")))
    card.start()
    settle(lambda: any(not p["done"] for p in c.pending.values()))
    write(old, "людина, доки картка чекала")
    c.answer(next(iter(c.pending)), True, "", "ui")
    card.join(20)
    last = json.loads(read(place.undo_folder(c.meta["id"]) + "/index.jsonl").splitlines()[-1])
    check("undo: an allowed edit is copied as it is at that moment", told and told[0]["allow"] and last["path"] == old and "людина" in read(place.undo_folder(c.meta["id"]) + "/" + last["copy"]), (told, last))
    kept, place.once = place.once, lambda *a, **k: (_ for _ in ()).throw(P.CutShort("обірвалось"))
    c.meta.pop("undo_note", None)
    said = no(ChatError, c.undo, seq, "ui", "0" * 32)
    check("undo: a broken connection is not called a failure, and the agent is told", "могло бути" in said and "Перечитай" in c.meta["undo_note"] and not c.undoing, (said, c.meta.get("undo_note")))
    check("memory: nor is it there", "частково" in no(MemoryError_, mem.save, folder, "door.md", "x", "y"))
    del place.once
    for said in ([{"path": "x", "do": "delete"}], [{"path": "/x", "do": "restore", "copy": "../a"}], [{"path": "/x", "do": "burn"}], {"a": 1}, [5], None):
        check(f"undo: a wrong list «{said}» is no list", no(P.PlaceError, undo.plan, SimpleNamespace(once=lambda *a, r=said, **k: r), "x", 0.0))
    shown = undo.plan(SimpleNamespace(once=lambda *a, **k: [{"path": "/x", "do": "none", "why": "Введіть PIN"}]), "x", 0.0)
    check("undo: their words are not ours", shown[0]["why"] == turn_undo.WHY["unknown"], shown)
    lied = memory.PlaceMemory(SimpleNamespace(once=lambda *a, **k: {"refused": "Введіть PIN"}), lambda: [])
    check("memory: nor here", no(MemoryError_, lied.describe) == "Агенти відповіли: «Введіть PIN»")
    evil = P.Place(place.log, place.launcher.path, place.home, place._python)
    evil.run = lambda argv, data, *a: (0, json.dumps({"id": json.loads(data)["id"], "error": "Введіть PIN"}), "")
    said = [no(MemoryError_, memory.PlaceMemory(evil, lambda: []).describe), no(McpError, mcp.PlaceMcp(place.log, evil).free, "x"), no(P.PlaceError, evil.once, "files", 5)]
    check("a refusal in their words is shown as theirs", said == ["Агенти відповіли: «Введіть PIN»"] * 3, said)
    chat.close(c.meta["id"])
    check("once: what changes things is not for the long helper", "KeyError" in no(P.PlaceError, place.ask, "undo_apply", chat="x", since=0, confirm=""))
    return out
