"""AH-340: дія каже, які параметри приймає; дозвіл на виклик знає дані; журнал, стан і файл запитів не тримають зайвого."""
import json, logging, pathlib, tempfile, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import action_params as P, actions as A, agent_gateway as g, approval_params as ap, builtin_actions, ha_ops_mcp, ha_tools as h, state as st, terminal_text, tg_request
from aihome_cc.standing_rules import Rules

ok = fail = 0
def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond: print("FAIL", name)
def no(fn, *a, **k):
    try: fn(*a, **k)
    except (g.GatewayError, A.ActionError, ValueError, ha_ops_mcp.OpsError) as e: return str(e)
    return ""
tmp, log, SEC = pathlib.Path(tempfile.mkdtemp()), logging.getLogger("t"), "Kalyna77" + "secret"; log.setLevel(logging.CRITICAL)
sent, ran, clock = [], [], [1000.0]
f = types.SimpleNamespace(journal=A.Journal(tmp / "j.jsonl"), telegram=types.SimpleNamespace(send=sent.append, _app_token=lambda: ""), config={"approvals.telegram": True})
f.actions = A.ActionRegistry(f.journal, log, tmp / "i.json", mask=lambda p: ap.masked(f, p), scrub=lambda p, t: ap.scrubbed(f, p, t))
def act(i, params=None, risk="confirm"): f.actions.register(A.Action(i, "Дія", risk, "опис", lambda p: ran.append(p) or "готово", target="Ціль", params=params))
act("old"); act("none", {}); act("typed", {"force": "boolean?", "n": "integer|null?", "name": "string"}); act("safe", {"note": "string?"}, "safe")
store = g.Approvals(tmp / "a.json", now=lambda: clock[0]); gw = f.gateway = g.AgentGateway(f, log, approvals=store, rules=Rules(tmp / "r.json"))
call = lambda i, p=None: gw.call("action_run", {"id": i, "params": p or {}}, "mcp:a")      # noqa: E731

# ---- опис параметрів ----
S = {"force": "boolean?", "n": "integer|null?", "name": "string"}
check("fits", not any(P.problem(S, p) for p in ({"name": ""}, {"name": "x", "force": False, "n": None}, {"name": "x", "n": 3})))
check("does not fit", all(P.problem(S, p) for p in ({}, {"name": 1}, {"name": "x", "force": "false"}, {"name": "x", "force": 1}, {"name": "x", "n": True}, {"name": "x", "n": 1.5}, {"name": "x", "z": 1})))
check("no description: everything, as before; an empty one: nothing", P.problem(None, {"x": 1}) == "" and P.problem({}, {}) == "" and "x" in P.problem({}, {"x": 1}))
check("a bad description does not load", all(no(act, "bad", s) for s in ({"x": "bool"}, {"x": "string??"}, {"x": ""}, {"x": 5}, ["x"])) and "bad" not in {a["id"] for a in f.actions.list()})
check("the agent sees what an action takes", {a["id"]: a.get("params") for a in gw.call("actions_list", {}, "mcp:a")["result"]["actions"]} == {"old": None, "none": {}, "typed": S, "safe": {"note": "string?"}})
check("refused before the owner is asked", "force" in no(call, "typed", {"name": "x", "force": "false"}) and no(call, "none", {"x": 1}) and "force" in no(gw.call, "dry_run", {"tool": "action_run", "args": {"id": "typed", "params": {"name": "x", "force": 0}}}, "mcp:a") and not store.pending())
check("…and from the window too", no(f.actions.run, "typed", "ui", {"name": 5}, True) and not ran and f.actions.running() == [])
builtin_actions.register(types.SimpleNamespace(actions=types.SimpleNamespace(register=lambda a: ran.append(a.params)), telegram=None, run_engine_now=None)); check("the core's own actions take nothing", ran and all(p == {} for p in ran)); ran.clear()

# ---- журнал і файли ----
r = call("old", {"password": SEC, "mode": "швидко", "title": "підробка"}); gw.decide(r["approval_id"], True, "ui"); row = f.journal.tail(1)[0]
check("the action got what the owner approved", ran == [{"password": SEC, "mode": "швидко", "title": "підробка"}])
check("the journal: parameters apart, the secret hidden", row["params"]["args"] == {"password": "•••", "mode": "швидко", "title": "підробка"} and "title" not in row["params"] and SEC not in (tmp / "j.jsonl").read_text(encoding="utf-8"))
check("agents read the journal without them", "швидко" not in json.dumps(gw.call("journal", {}, "mcp:b")["result"], ensure_ascii=False) and any(e["action"] == "old" for e in gw.call("journal", {}, "mcp:b")["result"]["entries"]))
seen = []; f.actions.register(A.Action("peek", "Д", "safe", "", lambda p: seen.append((tmp / "i.json").read_text(encoding="utf-8")) or "ок")); f.actions.run("peek", "ui", {"password": SEC}); check("…nor does the mark of a running action hold it", seen and SEC not in seen[0])
check("masked: the original stays, lists and pairs too", (lambda p: (ap.masked(f, p), p))({"l": ["a", {"name": "password", "value": SEC}], "k": 1}) == ({"l": ["•••", {"name": "•••", "value": "•••"}], "k": 1}, {"l": ["a", {"name": "password", "value": SEC}], "k": 1}) and ap.masked(f, {}) == {})
keep = ap.chat_text.known_secrets; ap.chat_text.known_secrets = lambda _f=None: 1 / 0; check("could not check: all hidden", ap.masked(f, {"x": "y"}) == {"•••": "•••"}); ap.chat_text.known_secrets = lambda _f=None: ["abcdef123"]; check("a secret for a name: all hidden", ap.masked(f, {"abcdef123": 1}) == {"•••": "•••"}); ap.chat_text.known_secrets = keep
disk = lambda: {x["id"]: x for x in json.loads((tmp / "a.json").read_text(encoding="utf-8"))}      # noqa: E731
check("a decided request keeps its parameters for a while", "args" in disk()[r["approval_id"]])
d = call("old", {"q": 1}); gw.decide(d["approval_id"], False, "ui"); e = call("old", {"q": 2}); clock[0] += 901; store.pending(); w = call("old", {"q": 3}); store.pending()
check("…then not; the waiting one keeps them", "args" not in disk()[r["approval_id"]] and "args" not in disk()[d["approval_id"]] and disk()[w["approval_id"]]["args"]["params"] == {"q": 3} and not any(disk()[r["approval_id"]].get(k) for k in ("shown_params", "rule", "effects", "opinion")) and "швидко" not in json.dumps(disk()[r["approval_id"]], ensure_ascii=False) and disk()[r["approval_id"]]["summary"] == "опис")
clock[0] += 901; store.pending(); clock[0] += 901; store.pending(); check("…an expired one as well", "args" not in disk()[e["approval_id"]] and "args" not in disk()[w["approval_id"]])
asks = tg_request.MozokAsks(f, lambda s: s, "uk", lambda s: s.split("\n")); check("Telegram cannot check what is gone: not shown", asks._why_not(store.get(d["approval_id"])) == tg_request.SECRET)
run1 = call("old", {"q": 9}); gw.approvals.decide(run1["approval_id"], True, "ui"); clock[0] += 5000; store.pending(); check("one still being carried out keeps them", "args" in disk()[run1["approval_id"]])

# ---- старі рядки, підсумки й помилки ----
f.journal.add("mcp:a", "old", True, "готово", {"password": SEC, "note": "давні слова"}); f.journal.add("ui", "mcp.rule", True, 'Сталий дозвіл агентам: Дія — Ціль (note = "давні слова")'); f.journal.add("mcp:a", "ha.config.save", True, "т", {"kind": "scene", "id": "5"})
j = gw.call("journal", {"limit": 3}, "mcp:b")["result"]["entries"]; check("rows from before the update are slim too", "давні слова" not in json.dumps(j, ensure_ascii=False) and SEC not in json.dumps(j) and j[0]["params"] == {"kind": "scene", "id": "5"} and j[1]["result"] == "Сталий дозвіл агентам: Дія — Ціль")
def quotes(p): raise (A.ActionError if p.get("own") else ValueError)(f"невідоме значення {p['password']}")
f.actions.register(A.Action("quotes", "Д", "safe", "", quotes)); said = [f.actions.run("quotes", "ui", {"password": SEC, **o})["result"] for o in ({"own": True}, {})]
check("neither the result nor an unexpected error quotes the secret", said == ["невідоме значення •••", "Помилка: ValueError"]); no(gw.call, "action_run", {"id": "quotes", "params": {"password": SEC, "own": True}}, "mcp:a")
check("…nor the row about a failure; nor what another agent reads", SEC not in (tmp / "j.jsonl").read_text(encoding="utf-8").split("давні слова")[-1] and (lambda e: (e["action"], e["ok"]) == ("quotes", False) and not e["params"] and SEC not in e["result"])(gw.call("journal", {"limit": 1}, "mcp:b")["result"]["entries"][0]))
(tmp / "i2.json").write_text(json.dumps({"old": {"id": "old", "actor": "mcp:a", "params": {"password": SEC, "n": 1}, "started": 1.0}}), encoding="utf-8"); j2 = A.Journal(tmp / "j2.jsonl"); A.ActionRegistry(j2, log, tmp / "i2.json", mask=lambda p: ap.masked(f, p)); check("a mark left by the old version is masked", j2.tail(1)[0]["params"] == {"args": {"password": "•••", "n": 1}})
check("another agent does not read the words of a failure", (lambda e: "error" not in e["params"] and e["result"] == "Дія — Ціль")(ap.slim_row({"action": "failed.action_run", "result": "Дія: слова", "params": {"title": "Дія", "target": "Ціль", "error": "слова"}}, agent=True)))
check("…nor a parameter of an old row that is called like a field of the journal; old results are cleaned too", (lambda a, b: a["params"] == {"chat": "c"} and SEC not in a["result"] and b["params"] == {} and SEC not in b["result"])(
    ap.slim_row({"action": "old", "result": f"Невідоме значення: {SEC}", "params": {"password": SEC, "title": SEC, "chat": "c"}}), ap.slim_row({"action": "old", "result": f"ні: {SEC}", "params": {"id": {"password": SEC}}})))
say = lambda p, text: ap.scrubbed(f, p, text)      # noqa: E731
odd = 'Kal\\yna"7\n7x'; big2 = {"password": "pass.word77", "actions": [{"target": "light.room_7", "note": "слово " * 4000}]}
check("…nor the names of entities, but a password that looks like one goes", say(big2, "light.room_7 не знайдено, light.turn_on, pass.word77") == "light.room_7 не знайдено, light.turn_on, •••")
old_fail = ap.slim_row({"action": "failed.ha_call", "result": f"Дія — password: {SEC}", "params": {"title": "Дія", "target": "x", "error": f"password: {SEC}"}}); check("an old failure is cleaned for a device too", SEC not in json.dumps(old_fail) and old_fail["params"]["title"] == "Дія")
check("a quoted secret is found as repr and as JSON write it", not any("yna" in say({"password": odd}, t) for t in (f"ні: {odd}", f"ні: {odd!r}", "ні: " + json.dumps({"p": odd}))))
check("a short value does not open the tail of a longer one", say({"password": "abcd12", "token": "abcd12-XYZ99"}, "x abcd12-XYZ99 y abcd12") == "x ••• y •••")
check("a tiny value is hidden only as a whole word", say({"pin": 1, "password": "ab"}, "Готово: 11 з 21 за 10:15, tab, ab") == "Готово: 11 з 21 за 10:15, tab, •••")
big = {"password": SEC, "config": {"text": "слово " * 4000}}; check("too big to check: the words of the error stay, its values do not", say(big, f"Home Assistant не відповідає: {SEC}") == "Home Assistant не відповідає: •••")
bad = f.actions.register(A.Action("odd", "Д", "confirm", "опис", lambda p: "ок", target="Ціль")); keep_run = gw._perform; gw._perform = lambda *a: (_ for _ in ()).throw(ValueError(f"відхилено: {SEC!r}"))
req = call("odd", {"password": SEC}); gw.decide(req["approval_id"], True, "ui"); gw._perform = keep_run
check("the error kept with the request has no secret", disk()[req["approval_id"]]["result"] == "відхилено: '•••'" and SEC not in json.dumps(disk()[req["approval_id"]]["result"]))
(tmp / "i3.json").write_text(json.dumps({"~old:1": {"id": "old", "actor": "mcp:a", "params": {"args": {"password": SEC}}, "started": 1.0, "ok": False, "result": f"ні: {SEC}"}}), encoding="utf-8"); j3 = A.Journal(tmp / "j3.jsonl"); A.ActionRegistry(j3, log, tmp / "i3.json", mask=lambda p: ap.masked(f, p), scrub=lambda p, t: ap.scrubbed(f, p, t))
check("an old mark of a finished action: its result and a parameter called args are masked too", SEC not in (tmp / "j3.jsonl").read_text(encoding="utf-8") and j3.tail(1)[0]["ok"] is False)
check("parameters are an object", no(f.actions.run, "typed", "ui", ["force"], True) and no(f.actions.run, "old", "ui", ["force"], True)); check("an update request without a version, from the old version, is over", ap.unseen({"tool": "update_install", "args": {"entity": "update.x"}}) and not ap.unseen({"tool": "update_install", "args": {"entity": "update.x", "to": "2"}}))
mine = call("old", {"z": 1}); [x for x in store._items if x["id"] == mine["approval_id"]][0]["chat"] = "c1"; gw.decide(mine["approval_id"], True, "ui"); look = lambda c: (lambda t: (gw.call("approval_status", {"id": mine["approval_id"]}, "mcp:a")["result"], A.ORIGIN.reset(t))[0])(A.ORIGIN.set({"chat": c}))      # noqa: E731
check("the result is for the conversation that asked", look("c1")["result"] == "готово" and look("c2")["status"] == "done" and "result" not in look("c2"))

# ---- стан для інших агентів ----
p = call("old", {"note": "слова агента"}); keep_build, st.build = st.build, lambda _f: {"approvals": store.pending(), "inbox": [1], "x": 1}
s = gw.call("state", {}, "mcp:b")["result"]; st.build = keep_build
check("another agent sees that a request waits, not its words", "слова агента" not in json.dumps(s, ensure_ascii=False) and s["approvals"][-1]["title"] == "Дія" and s["x"] == 1 and "inbox" not in s)

# ---- сталий дозвіл на виклик Home Assistant ----
rule = lambda data, service="light.turn_on", ents=("light.hall",): h.mcp_rule("ha_call", {"service": service, "entities": list(ents), "data": data}, "", "Хол")      # noqa: E731
check("no data: the same key as before", rule({}) == {"key": "ha_call:light.turn_on:light.hall", "title": "light.turn_on", "target": "Хол"})
check("with data: for exactly those, and it says which", len({rule(x)["key"] for x in ({}, {"brightness_pct": 10}, {"brightness_pct": 100}, {"brightness_pct": "10"})}) == 4 and rule({"brightness_pct": 10})["target"] == "Хол (brightness_pct = 10)")
check("the order does not matter; a secret or a long one: no permission", rule({"a": 1, "b": 2})["key"] == rule({"b": 2, "a": 1})["key"] and rule({"password": SEC}) is None and rule({"x": "я" * 400}) is None)
long = rule({"text": "скажи\nщось"}); check("the journal names it without the agent's words", ap.journal_rule(long) == ("light.turn_on — Хол", {"rule": long["target"]}) and ap.journal_rule(rule({})) == ("light.turn_on — Хол", None) and ap.journal_rule({"key": "ha_call:x?{зіпсоване", "title": "t", "target": "слова"}) == ("t", {"rule": "слова"}))
check("nor does a device without the full level see them", "щось" not in json.dumps(ap.slim_rules([long], "act"), ensure_ascii=False) and ap.slim_rules([long], "full") == [long] and ap.slim_row({"action": "mcp.rule", "params": {"rule": "x", "args": {}, "chat": "c"}})["params"] == {"chat": "c"} and ap.slim_row({"params": None}) == {"params": None})
q = call("old", {"who": "той"}); gw.decide(q["approval_id"], True, "ui", True); gw.rule_errands(gw.rules.list()[-1]["key"], True, "ui"); gw.revoke(gw.rules.list()[-1]["key"], "ui")
rows = [e for e in f.journal.tail(20) if e["action"] == "mcp.rule" and "rule" in e["params"]]; check("given, allowed in errands, revoked: three rows, the words only in the parameters", len(rows) == 3 and not any("той" in e["result"] for e in rows) and all("той" in e["params"]["rule"] for e in rows))

# ---- оновлення: рівно та версія; висновок видно ----
plan = {"entity": "update.x", "from": "1", "to": "2", "risk": "confirm", "title": "Оновити X", "target": "X"}; started = []
fo = types.SimpleNamespace(ops=types.SimpleNamespace(plan_update=lambda e: dict(plan), start=lambda p, by: started.append(p["to"]) or {"id": "op"}))
clean = ha_ops_mcp.mcp_plan(fo, "update_install", {"entity": "update.x"})[0]; ha_ops_mcp.mcp_execute(fo, "update_install", clean, "a"); plan["to"] = "3"
check("the approved version is installed, a newer one is not", clean == {"entity": "update.x", "to": "2"} and started == ["2"] and "версія змінилась" in no(ha_ops_mcp.mcp_execute, fo, "update_install", clean, "a") and started == ["2"])
check("the verdict is on the card word for word", ap.rows(f, "update_review", {"entity": "update.x", "version": "2", "risk": "low", "why": "дрібне", "benefit": ""}) == [{"name": "version", "value": '"2"'}, {"name": "risk", "value": '"low"'}, {"name": "why", "value": '"дрібне"'}])

# ---- сповіщення й текст у термінал ----
mute = lambda m: gw.call("notifications_mute", {"minutes": m}, "mcp:a")      # noqa: E731
check("minutes are whole: half a minute is not «until cancelled»", all(no(mute, m) for m in (0.5, 1.5, float("nan"), float("inf"), True, -1)) and store.get(mute(60.0)["approval_id"])["args"] == {"minutes": 60})
check("nothing unseen is typed", terminal_text.one_line("a\x1b[2J\x9b31m\u202eb\u2028c\u200bd\U000e0041\ufe01") == "a [2J 31m b c d" and "x" * 2 == terminal_text.one_line("".join(["x", "\u200d\ufe0f" * 9, "x"])).replace(" ", "") and not any(ord(c) > 127 for c in terminal_text.one_line("a\u034f\u115f\u1160\u17b4\u180b\u180f\u2800\u3164\uffa0\U000e0002b")) and terminal_text.one_line("a" + " " * 3000 + "b") == "a b" and terminal_text.one_line("❤️\u200d🔥 👍🏽") == "❤️\u200d🔥 👍🏽" and terminal_text.one_line("👨\u200d👩 ok\ufe0f") == "👨\u200d👩 ok" and terminal_text.one_line("\u200b\n") == "")
check("the sign of plain style is not a place to hide", terminal_text.one_line("r\ufe0e\ufe0em\U0001d159") == "r m")
check("a target that looks like a password does not go to the chat", SEC not in ap.for_chat(f, {"title": "Дія", "target": f"password={SEC}"}) and ap.for_chat(f, {"title": "Дія", "target": "Ціль"}) == "Дія: Ціль" and sent and sent[0].startswith("Mozok: mcp:a просить дозволу — Дія: Ціль."))
print(f"{ok} ok, {fail} fail"); raise SystemExit(1 if fail else 0)
