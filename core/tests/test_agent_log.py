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
def row(ago, actor, action, good, result, **params): return {"ts": NOW - ago, "actor": actor, "action": action, "ok": good, "result": result, "params": params}
def chat(cid, *ev): return types.SimpleNamespace(meta={"id": cid, "title": "Розмова " + cid}, lock=threading.RLock(), events=[{"seq": i, **e} for i, e in enumerate(ev)])
J = sorted([
    row(1 * H, "mcp:Claude Code", "ha.config.save", True, "Автоматизація «Вечір» збережена", chat="a", approval="ap_1", kind="automation", id="1"),
    row(0.9 * H, "mcp:Claude Code", "ha.config.save", True, "Автоматизація «Вечір» збережена ще раз", kind="automation", id="1"),
    row(0.8 * H, "mcp:Claude Code (дозволив ui)", "failed.ha_call", False, "Увімкнути — Лампа: 500", approval="ap_gone", title="Увімкнути", target="Лампа", error="500"),
    row(1.8 * H, "ядро", "ops.restart", True, "Перезапустити — Plex: повернулось усе"),
    row(0.7 * H, "ядро", "mcp.interrupted", None, "Запит mcp:Codex: Оновити — Аддон. Ядро зупинилось: невідомо"),
    row(1.1 * H, "mcp:Claude Code (дозволив ui)", "ha.config.save", False, "Автоматизація «Ранок» не завантажилась", kind="automation", id="2"),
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
C = chat("c", T(700, "u1", "Bash", command="rm x"), {"kind": "ask", "req": "u", "tool_id": "u1", "t": NOW - 699}, {"kind": "answer", "req": "u", "allow": False, "by": "mozok", "t": NOW - 600}, R(599, "u1", False),
         T(690, "f1", "Edit", file_path="never.yaml"), R(689, "f1", False), T(680, "g1", "Edit", file_path="later.yaml"), R(679, "g1", False), T(670, "g2", "Edit", file_path="later.yaml"), R(669, "g2"),
         T(660, "h1", "Write", file_path="guarded.yaml"), {**R(659, "h1", False), "text": "Стоп. " + al.ERRAND_MARK}, T(650, "k1", "Bash", command="format e:", description="Перевірити вільне місце"), R(649, "k1"))
r = al.build(J, [A, B, C], NOW, requests=[{"id": "ap_1", "summary": "що саме просив", "state": "done", "decided_at": NOW - H}])
d0 = {g["kind"]: g for g in r["days"][0]["groups"]}; d1 = {g["kind"]: g for g in r["days"][1]["groups"]}; w = {g["kind"]: g for g in r["week"]}
check("seven days, today first", [x["day"] for x in r["days"]][:2] == ["2026-06-10", "2026-06-09"] and len(r["days"]) == 7)
check("automations: two saves of one are one; the failed one apart", (d0["automations"]["n"], d0["automations"]["failed"]) == (1, 1))
check("a long action is one row with its outcome", d0["restarts"]["n"] == 1 and "повернулось усе" in d0["restarts"]["items"][0]["result"] and d0["restarts"]["items"][0]["who"] == "Jarvis")
check("a failed update belongs to the day it started", d1["updates"]["failed"] == 1 and (lambda x: (x["title"], x["target"], x["result"]))(d1["updates"]["items"][0]) == ("Оновити", "Frigate", "не піднявся"))
check("refusals: by the owner, by the rule, in a conversation", d0["denied"]["n"] == 4 and {x["who"] for x in d0["denied"]["items"]} == {"Codex", ""} and any((x.get("title"), x.get("target")) == ("Вимкнути", "Радіо: 5 ГГц") for x in d0["denied"]["items"]))
check("ten edits of one file are one file", (d0["files"]["n"], d0["files"]["failed"], len(d0["files"]["items"])) == (2, 1, 3))
check("nobody answered: neither run nor refused", "rm x" not in str(r))
check("the errand guard's refusal is a refusal", any("guarded.yaml" in (x.get("text") or "") for x in d0["denied"]["items"]))
check("the command itself is shown, the agent's words are a note", any(x["text"] == "format e:" and x["note"] == "Перевірити вільне місце" for x in d0["commands"]["items"]))
check("an approved action that failed, and one cut by a restart", d0["devices"]["failed"] == 1 and d0["devices"]["n"] == 0 and any((x["target"], "невідомо" in x["result"]) == ("Аддон", True) for x in d0["other"]["items"]))
check("a refused command is not counted as run", d0["commands"]["n"] == 2 and d0["commands"]["failed"] == 1)
check("a secret in a command is hidden", "hunter2x" not in str(r))
check("the owner's own actions and requests are not here", "власник" not in str(r) and "Запит на схвалення" not in str(r) and "Помічено" not in str(r))
check("older than a week is out", "jobs" not in w and w["pauses"]["n"] == 1)
week = al.build([x for x in J if "ще раз" not in x["result"]], [A, B, C], NOW, requests=[{"id": "ap_1", "summary": "що саме просив", "state": "done", "decided_at": NOW - H}])["week"]
linked = next(g for g in week if g["kind"] == "automations")["items"]
check("a link to the conversation and the request only when the journal knows them", [(x.get("chat"), (x.get("request") or {}).get("summary")) for x in linked] == [("a", "що саме просив"), (None, None)])
check("refusals come first", r["days"][0]["groups"][0]["kind"] == "denied")
check("other servers", d0["mcp"]["n"] == 1 and d0["mcp"]["items"][0]["text"] == "github · get_issue")
check("an edit that still waits for permission is not done yet", "чекає дозволу" not in str(r))
again = [row(9 * H, "mcp:Jarvis", "ops.restart", True, "Розпочато: Перезапустити — Plex"), row(8.9 * H, "ядро", "ops.restart", True, "Перезапустити — Plex: повернувся"),
         row(2 * H, "ui", "ops.restart", True, "Розпочато: Перезапустити — Plex"), row(1.9 * H, "ядро", "ops.restart", False, "Перезапустити — Plex: не піднявся")]
got = al.build(again, [], NOW)["week"][0]
check("the owner's later restart does not rewrite the agent's result", (got["n"], got["failed"], got["items"][0]["result"]) == (1, 0, "повернувся"))
check("nothing yet", all(not x["groups"] for x in al.build([], [], NOW)["days"]))
# AH-298: історія обірвана — сказати
check("a journal that no longer reaches back seven days says so; one never shortened or shortened earlier does not",
      [al.build([], [], NOW, journal_since=x)["cut"] for x in (NOW - 3600, None, NOW - 9 * 86400)] == [True, False, False])
from aihome_cc import actions
import json, pathlib, tempfile
jp = pathlib.Path(tempfile.mkdtemp()) / "journal.jsonl"; j = actions.Journal(jp)
line = lambda i: json.dumps({"ts": 1000.0 + i, "actor": "ui", "action": "a", "ok": True, "result": "r"})      # noqa: E731
jp.write_text("\n".join(line(i) for i in range(actions._JOURNAL_KEEP + 500)) + "\n", encoding="utf-8"); j.tail(1)
long = j.since()
jp.write_text("\n".join(line(i) for i in range(2 * actions._JOURNAL_KEEP + 1)) + "\n", encoding="utf-8"); j.tail(1)
check("the journal remembers where it was shortened, and only then", long is None and j.since() == 1000.0 + actions._JOURNAL_KEEP + 1)
from aihome_cc import chats as _ch
check("the chat limit is the same number in both places", al.KEEP_EVENTS == _ch.KEEP_EVENTS)

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
