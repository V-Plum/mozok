"""Межі розмови: дозвіл на час (AH-240) і бюджет ходу (AH-239) — час, кроки, частка ліміту підписки."""
import sys, pathlib, tempfile, threading, logging
import _env  # noqa: F401 — ізольована тека даних
from _claude_cli import procs, spawn, settle
from aihome_cc import chats as ch

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)

log = logging.getLogger("t")
tmp = pathlib.Path(tempfile.mkdtemp())

# AH-240: дозвіл на час — інструмент годину не питає, потім питає знову
tclock = [5000.0]
tdir = pathlib.Path(tempfile.mkdtemp())
regT = ch.ChatRegistry(log, state=tdir, exe=lambda: "claude.exe", spawn=spawn, ask_wait=5, reaper=False, now=lambda: tclock[0])
w = regT.create(cwd=str(tmp))
def ask_bg(tool, tid):
    th = threading.Thread(target=lambda: w.ask(tool, {"command": "ls"}, tid)); th.start()
    settle(lambda: w.public()["waiting"] == 1 and any(e["kind"] == "ask" and e.get("tool_id") == tid for e in w.events))
    return th, [e for e in w.events if e["kind"] == "ask"][-1]["req"]
th, rq = ask_bg("Bash", "h1")
check("minutes with allow make a temporary rule", w.answer(rq, True, "", "ui", False, None, 60) == "Bash" and w.public()["allow"] == []
      and w.public()["allow_until"] == {"Bash": 8600} and w.events[-1].get("until") == 8600 and "always" not in w.events[-1]); th.join(2)
n_ev = len(w.events); r = w.ask("Bash", {"command": "ls"}, "h2")
check("temporary rule allows at once and says so", r == {"allow": True, "message": ""} and w.events[-1]["kind"] == "auto" and w.events[-1].get("temp") is True and len(w.events) == n_ev + 1)
check("temporary rule survives a restart", ch.ChatRegistry(log, state=tdir, exe=lambda: "claude.exe", spawn=spawn, reaper=False, now=lambda: tclock[0]).get(w.meta["id"]).public()["allow_until"] == {"Bash": 8600})
tclock[0] = 8601.0
th, rq = ask_bg("Bash", "h3")
check("after the time the agent asks again and the rule is gone", w.public()["allow_until"] == {} and w.public()["waiting"] == 1)
check("bad minutes make no rule", all(ch.rule_minutes(x) is None for x in (0, -5, 1441, 1.5, "60", True, None, float("nan"))) and ch.rule_minutes(60) == 60 and ch.rule_minutes(60.0) == 60
      and w.answer(rq, True, "", "ui", False, None, 99999) is None and w.public()["allow_until"] == {}); th.join(2)
th, rq = ask_bg("Bash", "h4")
check("deny with minutes makes no rule", w.answer(rq, False, "", "ui", False, None, 60) is None and w.public()["allow_until"] == {}); th.join(2)
th, rq = ask_bg("Bash", "h5"); w.answer(rq, True, "", "ui", False, None, 60); th.join(2)
th, rq = ask_bg("Read", "h6"); w.answer(rq, True, "", "ui", False, None, 10); th.join(2)
check("forget removes a temporary rule", w.forget("Read") is True and w.public()["allow_until"] == {"Bash": 12201} and w.forget("Read") is False)
th, rq = ask_bg("Read", "h7")
check("a temporary rule covers only its tool and its chat", w.public()["allow_until"].keys() == {"Bash"} and regT.create(cwd=str(tmp)).public()["allow_until"] == {})
check("always beats minutes and replaces the temporary rule", w.answer(rq, True, "", "ui", True, None, 60) == "Read" and w.public()["allow"] == ["Read"] and "Read" not in w.public()["allow_until"]); th.join(2)
w.meta["allow_until"] = {"Bash": 12201, "Junk": "soon", "Old": 1, "Far": tclock[0] + 10 * 86400, "Flag": True}
check("broken, expired and impossibly long entries are dropped", w.public()["allow_until"] == {"Bash": 12201})
tclock[0] -= 500000
check("a clock set far back does not stretch a temporary rule", w.public()["allow_until"] == {})
tclock[0] += 500000
# дві відповіді на один запит: друга не проходить і правила не лишає
th, rq = ask_bg("Grep", "h9")
w.answer(rq, False, "", "ui")
try: w.answer(rq, True, "", "web:P", False, None, 60); second = "passed"
except ch.ChatError: second = "refused"
th.join(2)
check("a second answer to the same request is refused and leaves no rule", second == "refused" and "Grep" not in w.public()["allow_until"])
th, rq = ask_bg("Grep", "h10")
p10 = w.pending[rq]; p10["claimed"] = True          # відповідь власника вже взяла запит
w._settle(p10, False, "пізно", "mozok")
check("a request taken by the owner's answer is not closed by another path", p10["done"] is False)
w._settle(p10, True, "", "ui", claimed=True); th.join(2)
th, rq = ask_bg("Glob", "h11")
import concurrent.futures as cf
with cf.ThreadPoolExecutor(8) as ex:
    def one(i):
        try: return w.answer(rq, i % 2 == 0, "", "ui", False, None, 60)
        except ch.ChatError: return "refused"
    outs = list(ex.map(one, range(8)))
th.join(2)
last = [e for e in w.events if e["kind"] == "answer"][-1]
check("of many simultaneous answers exactly one wins, and the rule matches what the card says",
      outs.count("refused") == 7 and (("Glob" in w.public()["allow_until"]) == bool(last["allow"])))
w.forget("Glob")
th, rq = ask_bg("Glob", "h12"); w.answer(rq, True, "", "ui", False, None, 60); th.join(2)
th, rq = ask_bg("LS", "h13"); w.answer(rq, True, "", "ui", False, None, 60); th.join(2)
with cf.ThreadPoolExecutor(2) as ex:
    list(ex.map(w.forget, ["Glob", "LS"]))
check("two removals at once both hold", not ({"Glob", "LS"} & w.public()["allow_until"].keys()))
th = threading.Thread(target=lambda: w.ask("AskUserQuestion", {"questions": [{"question": "Так?", "options": [{"label": "Так"}, {"label": "Ні"}]}]}, "h8")); th.start()
settle(lambda: w.public()["waiting"] == 1); rq = [e for e in w.events if e["kind"] == "ask"][-1]["req"]
w.answer(rq, True, "", "ui", False, {"0": "Так"}, 60); th.join(2)
check("a question never becomes a rule", "AskUserQuestion" not in w.public()["allow_until"] and w.public()["allow"] == ["Read"])

# AH-239: бюджет ходу — час, кроки, частка ліміту підписки
bclock = [9000.0]; lim = {"used": 10, "resets": 99999.0, "age": 0}
regB = ch.ChatRegistry(log, state=pathlib.Path(tempfile.mkdtemp()), exe=lambda: "claude.exe", spawn=spawn, reaper=False, now=lambda: bclock[0])
regB.limits_fn = lambda: {"items": [{"id": "five_hour", "used": lim["used"], "resets_at": lim["resets"]}, {"id": "seven_day", "used": 99, "resets_at": 99999.0}], "updated": bclock[0] - lim["age"]}
def bad_budget(raw):
    try: ch.budget_of(raw); return False
    except ch.ChatError: return True
check("budget is normalised and a wrong one is refused, not ignored", ch.budget_of({"minutes": 10, "steps": 0, "limit": None, "x": 5}) == {"minutes": 10}
      and ch.budget_of(None) == {} and ch.budget_of({}) == {} and ch.budget_of({"steps": 40.0, "limit": 80}) == {"steps": 40, "limit": 80}
      and all(bad_budget(x) for x in ({"minutes": -1}, {"minutes": 1441}, {"steps": 1.5}, {"limit": 101}, {"limit": "80"}, {"steps": True}, {"minutes": float("nan")}, {"minutes": float("inf")}, {"steps": 1e999}, [1], "x")))
tool_use = lambda i: {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"s{i}", "name": "Read", "input": {}}]}}
fin = lambda: {"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5}
g1 = regB.create(cwd=str(tmp), budget={"steps": 2})
check("a chat can be created with a budget and shows it", g1.public()["budget"] == {"steps": 2} and regB.describe()["budget_max"]["limit"] == 100)
g1.send("працюй", "ui"); pg = procs[-1]
pg.stdout.put(tool_use(1)); pg.stdout.put(tool_use(2))
settle(lambda: g1.steps == 2)
check("within the step budget nothing happens", g1.over is None and not any(m.get("type") == "control_request" for m in pg.sent))
pg.stdout.put(tool_use(3))
check("the step over the budget softly interrupts the turn", settle(lambda: g1.over == {"kind": "steps", "n": 2}) and pg.sent[-1]["request"] == {"subtype": "interrupt"} and pg.code is None)
pg.stdout.put(fin())
check("the summary names the budget and the counters reset", settle(lambda: not g1.busy) and g1.events[-1]["kind"] == "result" and g1.events[-1]["budget"] == {"kind": "steps", "n": 2}
      and g1.events[-1]["stopped"] is True and g1.steps == 0 and g1.over is None)
item = [i for i in g1.inbox() if i["kind"] in ("done", "failed")]
check("a budget stop is news in the inbox, unlike the owner's own stop", len(item) == 1 and item[0]["budget"] == {"kind": "steps", "n": 2} and g1.public()["unread"] is True)
g1.send("далі", "ui"); pg.stdout.put(tool_use(4)); settle(lambda: g1.steps == 1)
check("the next turn counts steps from zero", g1.over is None and g1.steps == 1)
pg.stdout.put(fin()); settle(lambda: not g1.busy)
check("a normal end carries no budget mark", "budget" not in g1.events[-1] and "stopped" not in g1.events[-1])
# час
regB.set_options(g1.meta["id"], budget={"minutes": 5})
g1.send("довго", "ui"); bclock[0] += 299
check("before the time is up the turn goes on", g1.check_budget() is None)
bclock[0] += 2
check("when the time is up the turn is stopped", g1.check_budget() == {"kind": "minutes", "n": 5} and g1.check_budget() is None and pg.sent[-1]["request"] == {"subtype": "interrupt"})
pg.stdout.put(fin()); settle(lambda: not g1.busy)
check("idle chat is never stopped by a budget", g1.check_budget() is None and g1.events[-1]["budget"]["kind"] == "minutes")
# частка ліміту підписки
regB.set_options(g1.meta["id"], budget={"limit": 80})
g1.send("ще", "ui")
check("below the subscription share the turn goes on", g1.check_budget() is None and "budget_blind" not in g1.public())
lim["used"] = 95; lim["resets"] = bclock[0] - 1
check("a limit window that has already reset does not count", g1.check_budget() is None and g1.public().get("budget_blind") is True)
lim["resets"] = None
check("a limit without a reset time is not trusted", g1.check_budget() is None)
lim["resets"] = 99999.0; lim["age"] = 3600; lim["used"] = 50
check("old data below the cap: the turn goes on, and the chat warns that the cap may act late", g1.check_budget() is None and g1.public().get("budget_blind") is True)
lim["used"] = 95
check("old data in a window still open is a lower bound: at the cap the turn is stopped; the weekly limit is not looked at",
      g1.check_budget() == {"kind": "limit", "n": 80, "used": 95})
pg.stdout.put(fin()); settle(lambda: not g1.busy)
try: g1.send("знову", "ui"); refused = False
except ch.ChatError as e: refused = "95 %" in str(e) and not g1.busy
check("a new turn is refused while the limit is already over the cap, instead of being started and stopped", refused)
lim["used"] = 10
regB.limits_fn = lambda: (_ for _ in ()).throw(RuntimeError("no file"))
g1.send("і ще", "ui")
check("unknown limits do not stop the turn", g1.check_budget() is None)
pg.stdout.put({"type": "rate_limit_event", "rate_limit_info": {"rateLimitType": "five_hour", "status": "allowed", "resetsAt": bclock[0] + 500}})
settle(lambda: g1.info.get("rate_limit"))
check("a limit report without a share says nothing about usage", g1.check_budget() is None and g1.public().get("budget_blind") is True)
pg.stdout.put({"type": "rate_limit_event", "rate_limit_info": {"rateLimitType": "five_hour", "utilization": 0.91, "resetsAt": bclock[0] + 500}})
settle(lambda: g1.info["rate_limit"].get("utilization"))
check("the chat's own limit report is enough when no terminal session reports", settle(lambda: g1.info.get("rate_limit")) and g1.check_budget() == {"kind": "limit", "n": 80, "used": 91})
pg.stdout.put(fin()); settle(lambda: not g1.busy); g1.info.pop("rate_limit", None)
regB.limits_fn = lambda: {"items": [{"id": "five_hour", "used": lim["used"], "resets_at": lim["resets"]}], "updated": bclock[0] - lim["age"]}
# субагенти, очікування власника, черга, процес, що вийшов сам
regB.set_options(g1.meta["id"], budget={"steps": 2})
g1.send("делегуй", "ui")
sub_use = lambda i: {"type": "assistant", "parent_tool_use_id": "task1", "message": {"content": [{"type": "tool_use", "id": f"u{i}", "name": "Read", "input": {}}]}}
for i in range(3): pg.stdout.put(sub_use(i))
check("sub-agent tool calls count as steps", settle(lambda: g1.over == {"kind": "steps", "n": 2}))
pg.stdout.put(fin()); settle(lambda: not g1.busy)
regB.set_options(g1.meta["id"], budget={"minutes": 5}); regB.ask_wait = 5
g1.send("спитай", "ui")
thb = threading.Thread(target=lambda: g1.ask("Bash", {"command": "ls"}, "b1")); thb.start()
settle(lambda: g1.public()["waiting"] == 1); bclock[0] += 3000
check("time spent waiting for the owner does not use up the budget", g1.check_budget() is None and g1.public()["waiting"] == 1)
g1.answer([e for e in g1.events if e["kind"] == "ask"][-1]["req"], True, "", "ui"); thb.join(2)
bclock[0] += 200
check("after the answer the clock goes on from where it stood", g1.check_budget() is None and g1.waited >= 3000)
bclock[0] += 200
check("and the budget still stops the turn when its own time is used", g1.check_budget() == {"kind": "minutes", "n": 5})
g1.replays = True; g1.owed = []                 # CLI підтверджує взяті повідомлення
g1.send("з черги", "ui")                       # повідомлення в черзі: після зупиненого ходу піде наступний
pg.stdout.put(fin()); settle(lambda: g1.events[-1]["kind"] == "result")
check("the next queued turn starts clean and is not marked as stopped", g1.busy and g1.over is None and g1.halting is None and g1.waited == 0)
pg.stdout.put({"type": "user", "isReplay": True, "message": {"role": "user", "content": "з черги"}}); pg.stdout.put(fin()); settle(lambda: not g1.busy)
news = [i for i in g1.inbox() if i["kind"] in ("done", "failed")]
check("the budget stop stays the news even after the queued turn finished normally", len(news) == 1 and news[0].get("budget") == {"kind": "minutes", "n": 5} and "stopped" not in g1.events[-1])
turn_before = g1.turn
g1.send("старе рішення", "ui"); g1.over = None
g1.interrupt("x", turn=turn_before)
check("a stop decided for a turn that is gone does not touch the next one", g1.busy and g1.halting is None and pg.code is None)
pg.stdout.put(fin()); settle(lambda: not g1.busy)
regB.set_options(g1.meta["id"], budget={"steps": 1})
g1.send("вийде сам", "ui"); pg.stdout.put(tool_use(21)); pg.stdout.put(tool_use(22))
settle(lambda: g1.over is not None); pg.exit(0)
check("a CLI that exits after the budget interrupt leaves a budget summary, not a crash report", settle(lambda: not g1.busy and not g1.alive() and g1.events[-1]["kind"] == "result")
      and g1.events[-1]["kind"] == "result" and g1.events[-1]["budget"] == {"kind": "steps", "n": 1} and g1.halting is None and g1.over is None)
g1.send("новий процес", "ui"); pg = procs[-1]; pg.stdout.put(tool_use(23)); pg.stdout.put(tool_use(24))
check("the budget works again in the next process", settle(lambda: g1.over == {"kind": "steps", "n": 1}))
g1.interrupt("Хід перервано власником.")
check("the owner's second stop kills the process and still reports the budget", pg.code == -9 and [e for e in g1.events if e["kind"] == "result"][-1].get("budget") == {"kind": "steps", "n": 1} and not g1.busy)
regB.set_options(g1.meta["id"], budget={"steps": 1})
g1.send("не слухає", "ui"); pg = procs[-1]; pg.stdout.put(tool_use(25)); pg.stdout.put(tool_use(26))
settle(lambda: g1.over is not None)
check("a CLI that ignores the interrupt is stopped after the grace time, with the budget summary", settle(lambda: pg.code == -9, 9) and [e for e in g1.events if e["kind"] == "result"][-1].get("budget") == {"kind": "steps", "n": 1})
g1.send("хід", "ui"); pg = procs[-1]; pg.stdout.put(fin()); settle(lambda: not g1.busy)
regB.set_options(g1.meta["id"], budget={})
# бюджет, заданий посеред ходу, діє одразу; зняття бюджету
g1.send("хід", "ui"); pg.stdout.put(tool_use(7)); pg.stdout.put(tool_use(8)); settle(lambda: g1.steps == 2)
check("a budget set during a turn applies at once and does not restart the process", regB.set_options(g1.meta["id"], budget={"steps": 1}) == ["budget"]
      and g1.over == {"kind": "steps", "n": 1} and pg.code is None and g1.alive())
pg.stdout.put(fin()); settle(lambda: not g1.busy)
check("an empty budget removes it and a wrong one changes nothing", regB.set_options(g1.meta["id"], budget={}) == ["budget"] and g1.public()["budget"] == {}
      and bad_budget({"steps": -3}) and regB.set_options(g1.meta["id"], title="Б") == ["title"])
try: regB.set_options(g1.meta["id"], title="Змінена", budget={"steps": "many"}); kept = False
except ch.ChatError: kept = g1.meta["title"] == "Б"
check("a wrong budget refuses the whole change", kept)
# CLI не послухався — процес зупинено, але підсумок про бюджет усе одно є
regB.set_options(g1.meta["id"], budget={"steps": 1})
g1.send("впертий", "ui"); pg2 = procs[-1]; pg = pg2
g1.over = {"kind": "steps", "n": 1}; g1.stop("Хід зупинено за бюджетом розмови.")
check("a hard stop over the budget still leaves a summary for the inbox", [e for e in g1.events if e["kind"] in ("result", "note")][-1].get("budget") == {"kind": "steps", "n": 1} and pg2.code == -9
      and any(i.get("budget") for i in g1.inbox()) and g1.over is None)
check("budget survives a restart", ch.ChatRegistry(log, state=regB.file.parent, exe=lambda: "claude.exe", spawn=spawn, reaper=False).get(g1.meta["id"]).public()["budget"] == {"steps": 1})

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
