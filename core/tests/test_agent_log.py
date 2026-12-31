"""AH-238: підсумок дій агентів — із журналу дій і подій розмов. Усе вигадане."""
import sys, threading, time, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_log as al

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

NOW = time.mktime((2026, 6, 10, 15, 0, 0, 0, 0, -1))
H = 3600
def row(ago, actor, action, good, result): return {"ts": NOW - ago, "actor": actor, "action": action, "ok": good, "result": result}
def chat(cid, *ev): return types.SimpleNamespace(meta={"id": cid, "title": "Розмова " + cid}, lock=threading.RLock(), events=[{"seq": i, **e} for i, e in enumerate(ev)])
J = sorted([
    row(1 * H, "mcp:Claude Code", "ha.config.save", True, "Автоматизація «Вечір» збережена"),
    row(1.1 * H, "mcp:Claude Code (дозволив ui)", "ha.config.save", False, "Автоматизація «Ранок» не завантажилась"),
    row(2 * H, "mcp:Jarvis (сталий дозвіл)", "ops.restart", True, "Розпочато: Перезапустити — Plex"),
    row(1.9 * H, "ядро", "ops.restart", True, "Перезапустити — Plex: повернувся за 40 с"),
    row(26 * H, "mcp:Jarvis", "ops.update", True, "Розпочато: Оновити — Frigate"),
    row(25.9 * H, "ядро", "ops.update", False, "Оновити — Frigate: не піднявся"),
    row(3 * H, "ui", "mcp.deny", True, "Відхилено запит mcp:Codex: Вимкнути — Радіо: 5 ГГц"),
    row(3.1 * H, "mcp:Codex", "mcp.request", True, "Запит на схвалення"),
    row(4 * H, "mcp:Codex", "mcp.host_restart", False, "Відмовлено: «Хост» — лише з вікна застосунку"),
    row(5 * H, "ui", "ha.config.save", True, "власник"), row(5 * H, "web:Телефон", "jobs.run", True, "власник"), row(5 * H, "ядро", "ops.restart", True, "Помічено: чуже — стежу"),
    row(9 * 24 * H, "mcp:Jarvis", "jobs.run", True, "давно"),
    row(30 * H, "mcp:Codex (тимчасовий дозвіл)", "notifications.mute", True, "Тиша"),
], key=lambda r: r["ts"])
T = lambda ago, tid, name, **inp: {"kind": "tool", "t": NOW - ago, "tool_id": tid, "name": name, "input": inp}
R = lambda ago, tid, good=True: {"kind": "tool_result", "t": NOW - ago, "tool_id": tid, "ok": good}
A = chat("a", T(H + 2, "m1", "mcp__mozok__mozok_ha_config_save"), R(H - 1, "m1"), T(600, "e1", "Edit", file_path=r"D:\a.yaml"), R(599, "e1"), T(500, "e2", "Edit", file_path=r"D:\a.yaml"), R(499, "e2"),
         T(400, "b1", "Bash", command="run --password hunter2x"), R(399, "b1", False), T(300, "r1", "Read", file_path="x"), T(200, "b2", "Bash", command="format d:"), {"kind": "ask", "req": "q", "tool_id": "b2", "t": NOW - 199},
         {"kind": "answer", "req": "q", "allow": False, "by": "ui", "t": NOW - 190}, R(189, "b2", False), T(100, "p", "ExitPlanMode"), {"kind": "ask", "req": "pp", "tool_id": "p", "plan": True}, {"kind": "answer", "req": "pp", "allow": False, "by": "ui"},
         T(90, "g", "mcp__github__get_issue"), R(89, "g"), T(85, "w", "Write", file_path="чекає дозволу"), T(80, "aa", "mcp__mozok_ask__x"))
B = chat("b", T(4 * H, "z", "mcp__mozok__mozok_restart"), R(3.9 * H, "z"))
r = al.build(J, [A, B], NOW)
d0 = {g["kind"]: g for g in r["days"][0]["groups"]}; d1 = {g["kind"]: g for g in r["days"][1]["groups"]}; w = {g["kind"]: g for g in r["week"]}
check("seven days, today first", [x["day"] for x in r["days"]][:2] == ["2026-06-10", "2026-06-09"] and len(r["days"]) == 7)
check("automations: both, one failed", (d0["automations"]["n"], d0["automations"]["failed"]) == (2, 1))
check("a long action is one row with its outcome", d0["restarts"]["n"] == 1 and "40 с" in d0["restarts"]["items"][0]["result"] and d0["restarts"]["items"][0]["who"] == "Jarvis")
check("a failed update belongs to the day it started", d1["updates"]["failed"] == 1 and "не піднявся" in d1["updates"]["items"][0]["result"])
check("refusals: by the owner, by the rule, in a conversation", d0["denied"]["n"] == 3 and {x["who"] for x in d0["denied"]["items"]} == {"Codex", ""} and any("Радіо: 5 ГГц" in (x.get("result") or "") for x in d0["denied"]["items"]))
check("ten edits of one file are one file", d0["files"]["n"] == 1 and len(d0["files"]["items"]) == 1)
check("a refused command is not counted as run", d0["commands"]["n"] == 1 and d0["commands"]["failed"] == 1)
check("a secret in a command is hidden", "hunter2x" not in str(r))
check("the owner's own actions and requests are not here", "власник" not in str(r) and "Запит на схвалення" not in str(r) and "Помічено" not in str(r))
check("older than a week is out", "jobs" not in w and w["pauses"]["n"] == 1)
check("a link to the conversation only when it is certain", [x.get("chat") for x in d0["automations"]["items"]] == ["a", None] and r["chats"] == {"a": "Розмова a", "b": "Розмова b"})
check("refusals come first", r["days"][0]["groups"][0]["kind"] == "denied")
check("other servers", d0["mcp"]["n"] == 1 and d0["mcp"]["items"][0]["text"] == "github · get_issue")
check("an edit that still waits for permission is not done yet", "чекає дозволу" not in str(r))
check("nothing yet", all(not x["groups"] for x in al.build([], [], NOW)["days"]))
print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
