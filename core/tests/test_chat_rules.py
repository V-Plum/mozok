"""«Завжди дозволяти» для командного рядка — на саму команду, а не на інструмент (AH-324)."""
import json
import logging
import pathlib
import sys
import tempfile
import threading
import time

import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import chat_base, chat_rules as cr, chats as ch

ok = fail = 0


def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond:
        print("FAIL", name)


R = cr.rule_of
check("a command rule holds the command itself", R("Bash", {"command": " git status "}) == "Bash: git status" and R("PowerShell", {"command": "ls"}) == "PowerShell: ls")
check("description, time limit and background do not change it", R("Bash", {"command": "ls", "description": "x", "timeout": 5, "run_in_background": True}) == "Bash: ls")
check("anything else does: folder, no sandbox", len({R("Bash", d) for d in ({"command": "ls"}, {"command": "ls", "cwd": "C:/a"}, {"command": "ls", "cwd": "C:/b"},
                                                                         {"command": "ls", "dangerouslyDisableSandbox": True})}) == 4)
check("a command cannot pretend to be a rule of another folder", R("Bash", {"command": 'x {"cwd": "C:/a"}: ls'}) != R("Bash", {"command": "ls", "cwd": "C:/a"}))
check("no command seen or too long: no standing rule", all(R("Bash", d) is None for d in ({}, None, {"command": ""}, {"command": ["ls"]}, {"command": "x" * cr.MAX_RULE})))
check("typing into a running program is never allowed for good: only the program is seen", R("CodexInput", {"command": "python"}) is None)
check("odd white space and text no file can hold", R("Bash", {"command": "ls\u00a0"}) != R("Bash", {"command": "ls"}) and R("Bash", {"command": "ls \ud800"}) is None)
check("other tools are as before", R("Edit", {"file_path": "a"}) == "Edit" and R("mcp__x__run", {"command": "ls"}) == "mcp__x__run" and R("", {}) is None)
check("old rules for a whole command line are dropped", cr.narrow(["Bash", "Edit", "Bash: ls", "PowerShell", 5, ""]) == ["Edit", "Bash: ls"] and cr.narrow(None) == [])
check("the journal gets one short line", cr.short("Bash: ls") == "Bash: ls" and cr.short("Bash: a\nb") == "Bash: a…" and len(cr.short("Bash: " + "x" * 999)) == 161)

tmp = pathlib.Path(tempfile.mkdtemp())
log = logging.getLogger("t")


def registry():
    return ch.ChatRegistry(log, state=tmp, exe=lambda: "claude.exe", spawn=lambda *a, **k: None, reaper=False, ask_wait=8)


reg = registry()
c = reg.create(cwd=str(tmp))


def ask(tool, data, **answer):
    """Поставити запит; повертає (чи питали власника, відповідь агентові, що повернуло рішення)."""
    got, ruled, n = {}, None, len(c.events)
    th = threading.Thread(target=lambda: got.update(c.ask(tool, data, "t")), daemon=True)
    th.start()
    end = time.time() + 5
    while th.is_alive() and not c.pending and time.time() < end:
        time.sleep(0.01)
    asked = bool(c.pending)
    if asked:
        ruled = c.answer(next(iter(c.pending)), answer.pop("allow", True), "", "ui", **answer)
    th.join(5)
    return asked, got.get("allow"), ruled, [e for e in c.events[n:] if e["kind"] == "ask"]


LS = {"command": "ls -la"}
one = ask("Bash", LS, always=True)
check("«always» on a command stores that command", one[:3] == (True, True, "Bash: ls -la") and one[3][0].get("exact") is True and c.public()["allow"] == ["Bash: ls -la"])
check("the same command does not ask", ask("Bash", dict(LS, description="інший опис"))[:2] == (False, True))
check("another command, a longer one and another shell do", all(ask(t, {"command": x}, allow=False)[:2] == (True, False) for t, x in (("Bash", "rm -rf x"), ("Bash", "ls -la; rm x"), ("PowerShell", "ls -la"))))
long = ask("Bash", {"command": "x" * (cr.MAX_RULE + 1)}, always=True)
check("a command too long to keep is allowed once only", long[:3] == (True, True, None) and long[3][0].get("exact") is False and c.public()["allow"] == ["Bash: ls -la"])
check("another tool is still allowed as a whole", ask("Edit", {"file_path": "a"}, always=True)[2] == "Edit" and "exact" not in ask("Read", {"file_path": "a"})[3][0])
check("for an hour covers every command of the tool", ask("PowerShell", {"command": "a"}, minutes=60)[2] == "PowerShell" and ask("PowerShell", {"command": "b" * 9000})[:2] == (False, True))
check("the rule survives a restart", registry().get(c.meta["id"]).public()["allow"] == ["Bash: ls -la", "Edit"])
check("removing it makes the agent ask again", c.forget("Bash: ls -la") and ask("Bash", LS, allow=False)[0])

c.meta["allow"] = [f"T{i}" for i in range(chat_base.MAX_RULES)]
over = ask("Bash", {"command": "one more"}, always=True)
check("a full list: the card says so instead of promising", over[:3] == (True, True, None) and over[3][0].get("exact") is False and over[3][0].get("full") is True)
other = ask("Edit", {"file_path": "a"}, always=True)
check("…for any tool", other[:3] == (True, True, None) and other[3][0].get("full") is True and "exact" not in other[3][0] and "full" not in one[3][0])
c.meta["allow"] = ["Edit"]
reg.save()

file = tmp / "agent_chats.json"
rows = json.loads(file.read_text(encoding="utf-8"))
rows[0]["allow"] = ["Bash", "Edit", "PowerShell"]
file.write_text(json.dumps(rows), encoding="utf-8")
reg = registry()
c = reg.get(c.meta["id"])
check("a whole-shell rule given before no longer holds after an update", c.public()["allow"] == ["Edit"] and ask("Bash", LS, allow=False)[0])

print(f"{ok} ok, {fail} fail")
sys.exit(bool(fail))
