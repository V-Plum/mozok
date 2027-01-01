"""AH-209: вхідна скринька розмов — запити дозволу, диф правки (AH-224), питання з варіантами (AH-222), план агента (AH-223)."""
import sys, json, pathlib, tempfile, threading, logging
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

# ---- AH-209: вхідна скринька ----
reg9 = ch.ChatRegistry(log, state=pathlib.Path(tempfile.mkdtemp()), exe=lambda: "claude.exe", spawn=spawn, ask_wait=5, reaper=False)
n = reg9.create(title="Скринька", cwd=str(tmp)); nid = n.meta["id"]
check("a new chat has nothing for the owner", reg9.inbox() == [] and n.public()["unread"] is False)
n.send("зроби", "ui"); pn = procs[-1]
pn.stdout.put({"type": "assistant", "message": {"content": [{"type": "text", "text": "Готово, зробив."}]}})
check("a running turn is not unread yet", settle(lambda: n.events[-1]["kind"] == "text") and reg9.inbox() == [])
got = {}
th = threading.Thread(target=lambda: got.update(n.ask("Bash", {"command": "dir"}, "t1")), daemon=True); th.start()
check("a permission request is in the inbox with its tool and input", settle(lambda: len(reg9.inbox()) == 1)
      and reg9.inbox()[0]["kind"] == "ask" and reg9.inbox()[0]["tool"] == "Bash" and reg9.inbox()[0]["input"] == {"command": "dir"}
      and reg9.inbox()[0]["chat"] == nid and reg9.inbox()[0]["title"] == "Скринька")
n.answer(reg9.inbox()[0]["req"], True, "", "ui"); th.join(2)
check("an answered request leaves the inbox", got.get("allow") is True and reg9.inbox() == [])
for lines, cut in ((60, False), (150, True)):      # the card over the window offers "Allow" only when it shows the whole edit
    body = "".join(f"line number {k}\n" for k in range(lines)) + "LAST\n"; (tmp / "card.txt").unlink(missing_ok=True)
    th = threading.Thread(target=lambda: n.ask("Write", {"file_path": str(tmp / "card.txt"), "content": body}, f"w{lines}"), daemon=True); th.start(); settle(lambda: len(reg9.inbox()) == 1); row = reg9.inbox()[0]
    check(f"a new file of {lines} lines: the card {'is marked as cut' if cut else 'is complete'}", bool(row.get("cut")) is cut and ("LAST" in json.dumps(row.get("diff"))) is not cut)
    n.answer(row["req"], False, "", "ui"); th.join(2)
pn.stdout.put({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5, "num_turns": 1, "usage": {}})
check("a finished turn nobody saw is unread, with the agent's last words", settle(lambda: len(reg9.inbox()) == 1)
      and reg9.inbox()[0]["kind"] == "done" and reg9.inbox()[0]["text"] == "Готово, зробив." and n.public()["unread"] is True)
last = n.events[-1]["seq"]
check("seeing an older event keeps it unread", n.mark_seen(last - 1) and len(reg9.inbox()) == 1)
check("seeing the result clears it, and is remembered", n.mark_seen(last + 50) and reg9.inbox() == [] and n.meta["seen"] == last
      and json.loads(reg9.file.read_text(encoding="utf-8"))[0]["seen"] == last and not n.mark_seen(1))
n.send("ще", "ui")
pn.stdout.put({"type": "result", "subtype": "error_max_turns", "is_error": True, "duration_ms": 5, "num_turns": 9, "usage": {}, "result": "Забагато кроків"})
check("a failed turn is listed as failed with its reason", settle(lambda: len(reg9.inbox()) == 1) and reg9.inbox()[0]["kind"] == "failed" and reg9.inbox()[0]["text"] == "Забагато кроків")
n.send("і ще", "ui"); n.interrupt("x", grace=30)
pn.stdout.put({"type": "result", "subtype": "error_during_execution", "is_error": True, "duration_ms": 5, "num_turns": 1, "usage": {}})
check("a turn the owner stopped is not news", settle(lambda: not n.busy) and reg9.inbox() == [])
import shutil      # власна копія: reg9 ще дописує свої файли у фоні
apart = pathlib.Path(tempfile.mkdtemp()); (apart / reg9.file.name).write_text(reg9._stored(), encoding="utf-8"); shutil.copytree(reg9.dir, apart / reg9.dir.name)
old = ch.ChatRegistry(log, state=apart, exe=lambda: "claude.exe", spawn=spawn, reaper=False)
del old.chats[nid].meta["seen"]; old.save()
old2 = ch.ChatRegistry(log, state=apart, exe=lambda: "claude.exe", spawn=spawn, reaper=False)
check("chats from before the inbox do not show up as unread", old2.inbox() == [] and old2.chats[nid].meta["seen"] == old2.chats[nid].seq)
from aihome_cc import state as st_mod
class F: pass
f9 = F(); f9.chats = reg9
n.send("останнє", "ui"); pn.stdout.put({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5, "num_turns": 1, "usage": {}}); settle(lambda: not n.busy)
box = st_mod.inbox(f9, [{"id": "ha", "items": [{"id": "ha:x", "title": "HA не відповідає", "state": "crit", "detail": "д", "paused": False},
                                             {"id": "ha:y", "title": "t", "state": "warn", "detail": "", "paused": True},
                                             {"id": "ha:z", "title": "t", "state": "ok", "detail": "", "paused": False}]}],
                   [{"id": "ap1", "created": 5.0, "title": "T", "target": "X", "actor": "mcp:a"}])
check("state inbox: approvals first, then chats, then live problems; chat text in untranslated fields",
      [i["kind"] for i in box] == ["approval", "done", "alert"] and box[0]["approval"] == "ap1" and box[1]["name"] == "Скринька"
      and "title" not in box[1] and box[2]["id"] == "alert:ha:x" and box[2]["group"] == "ha")
# ---- AH-224: правка файла — дифом ----
src = tmp / "conf.yaml"; src.write_text("a: 1\nb: 2\nc: 3\n", encoding="utf-8")
n.send("прав", "ui")
pn.stdout.put({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "e1", "name": "Edit", "input": {"file_path": "conf.yaml", "old_string": "b: 2", "new_string": "b: 20"}},
                                                             {"type": "tool_use", "id": "e2", "name": "Bash", "input": {"command": "ls"}}]}})
check("an Edit tool event carries a diff with line numbers from the chat folder; other tools do not",
      settle(lambda: n.events[-1].get("tool_id") == "e2") and n.events[-2]["diff"]["lines"] == ["@@ -2 +2 @@", "-b: 2", "+b: 20"] and "diff" not in n.events[-1])
gd = {}
big = "\n".join(f"k{i}: {i}" for i in range(300))
th = threading.Thread(target=lambda: gd.update(n.ask("Write", {"file_path": str(tmp / "fresh.yaml"), "content": big}, "e3")), daemon=True); th.start()
check("a permission request for a Write shows the new file as a diff; the inbox copy is shorter but counts the rest",
      settle(lambda: n.public()["waiting"] == 1) and n.events[-1]["diff"]["new"] is True and len(n.events[-1]["diff"]["lines"]) == 200 and n.events[-1]["diff"]["more"] == 100
      and len(reg9.inbox()[0]["diff"]["lines"]) == 80 and reg9.inbox()[0]["diff"]["more"] == 220 and reg9.inbox()[0]["diff"]["added"] == 300)
n.answer(reg9.inbox()[0]["req"], False, "", "ui"); th.join(2)
pn.stdout.put({"type": "result", "subtype": "success", "is_error": False, "duration_ms": 5, "num_turns": 1, "usage": {}}); settle(lambda: not n.busy)
n.mark_seen(n.seq)

# ---- AH-222: питання агента з варіантами ----
Q = {"questions": [{"question": "Який фрукт?", "header": "Фрукт", "multiSelect": False, "options": [{"label": "Яблуко", "description": "a"}, {"label": "Манго", "description": "m"}]},
                   {"question": "Які дні?", "header": "Дні", "multiSelect": True, "options": [{"label": "Пн"}, {"label": "Вт"}]}]}
n.meta["allow"] = ["AskUserQuestion"]                      # правило «завжди дозволяти» на питання не діє
gq = {}
th = threading.Thread(target=lambda: gq.update(n.ask("AskUserQuestion", Q, "q1")), daemon=True); th.start()
check("a question waits for the owner even with an allow rule, and is marked as a question",
      settle(lambda: n.public()["waiting"] == 1) and n.events[-1]["kind"] == "ask" and n.events[-1]["question"] is True
      and n.events[-1]["input"]["questions"][0]["options"][1]["label"] == "Манго" and reg9.inbox()[0]["question"] is True)
rq = reg9.inbox()[0]["req"]
def bad(fn):
    try: fn(); return False
    except ch.ChatError: return True
check("a partial or malformed answer is refused and the question stays", bad(lambda: n.answer(rq, True, "", "ui", False, {"Який фрукт?": "Манго"}))
      and bad(lambda: n.answer(rq, True, "", "ui", False, "x")) and n.public()["waiting"] == 1)
n.answer(rq, True, "", "ui", True, {"Який фрукт?": "Манго", "Які дні?": ["Пн", "Вт"], "зайве": "x"}); th.join(2)
check("answers go back as tool input: one string per question, lists joined, extras dropped",
      gq == {"allow": True, "message": "", "input": {**Q, "answers": {"Який фрукт?": "Манго", "Які дні?": "Пн, Вт"}}}
      and n.events[-1]["kind"] == "answer" and n.events[-1]["answers"]["Які дні?"] == "Пн, Вт" and "always" not in n.events[-1])
gq2 = {}
th = threading.Thread(target=lambda: gq2.update(n.ask("AskUserQuestion", Q, "q2")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
n.answer(reg9.inbox()[0]["req"], False, "", "ui"); th.join(2)
check("skipping a question tells the agent so, without input", gq2["allow"] is False and "пропустив" in gq2["message"] and "input" not in gq2)
gq4 = {}
mixed = {"questions": [{"question": "без варіантів"}, {"question": "Колір?", "options": [{"label": "Синій"}]}]}
th = threading.Thread(target=lambda: gq4.update(n.ask("AskUserQuestion", mixed, "q4")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
n.answer(reg9.inbox()[0]["req"], True, "", "ui", False, {"0": "Синій"}); th.join(2)
check("answers are numbered over the questions the window can show", gq4["input"]["answers"] == {"Колір?": "Синій"})
gq3 = {}
th = threading.Thread(target=lambda: gq3.update(n.ask("AskUserQuestion", {"nope": 1}, "q3")), daemon=True); th.start(); th.join(2)
check("a malformed AskUserQuestion falls back to the ordinary rule path", gq3 == {"allow": True, "message": ""})
n.meta["allow"] = []
# AH-223: план агента — окреме рішення власника; правила його не покривають, згода знімає режим плану
PLAN = {"plan": "# План\n\n1. Прочитати конфіг\n2. Змінити <b>одну</b> автоматизацію", "planFilePath": "C:/x/.claude/plans/p.md"}
n.meta["mode"] = "plan"; n.meta["allow"] = ["ExitPlanMode"]; n.meta["allow_until"] = {"ExitPlanMode": reg9.now() + 600}
gp = {}
th = threading.Thread(target=lambda: gp.update(n.ask("ExitPlanMode", PLAN, "p1")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
ask_ev = [e for e in n.events if e["kind"] == "ask"][-1]; item = [i for i in reg9.inbox() if i["kind"] == "ask"][-1]
check("a plan is never covered by an always or a timed rule: the owner is asked", not gp and ask_ev.get("plan") is True and ask_ev["plan_text"] == PLAN["plan"])
check("the inbox shows that a plan waits, with its beginning", item.get("plan") is True and item["text"].startswith("# План") and not item.get("question"))
check("a plan cannot be turned into a rule", n.answer(item["req"], False, "  спершу зроби копію  ", "ui", True, None, 60) is None)
th.join(2)
check("sent back: the agent gets the remarks and the chat stays in plan mode", gp["allow"] is False and "спершу зроби копію" in gp["message"] and "доопрацювати" in gp["message"]
      and n.meta["mode"] == "plan" and n.meta["allow"] == ["ExitPlanMode"])
gp2 = {}
th = threading.Thread(target=lambda: gp2.update(n.ask("ExitPlanMode", PLAN, "p2")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
rule = n.answer(reg9.inbox()[-1]["req"] if reg9.inbox()[-1]["kind"] == "ask" else [i for i in reg9.inbox() if i["kind"] == "ask"][-1]["req"], True, "", "ui", True, None, 60); th.join(2)
saved = [m for m in json.loads(reg9.file.read_text(encoding="utf-8")) if m["id"] == n.meta["id"]][0]
check("approved: the agent goes on, the chat leaves plan mode for good and no rule appears", gp2 == {"allow": True, "message": ""} and rule is None
      and n.meta["mode"] == "manual" and saved["mode"] == "manual" and n.meta["allow"] == ["ExitPlanMode"])
gp3 = {}
th = threading.Thread(target=lambda: gp3.update(n.ask("ExitPlanMode", {"plan": "x" * (ch.MAX_PLAN + 5)}, "p3")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
big = [e for e in n.events if e["kind"] == "ask"][-1]
check("a huge plan is cut in the feed and says so", len(big["plan_text"]) == ch.MAX_PLAN and big.get("plan_cut") is True)
n.answer(big["req"], False, "", "ui"); th.join(2)
gp4 = {}
th = threading.Thread(target=lambda: gp4.update(n.ask("ExitPlanMode", {"nope": 1}, "p4")), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
odd = [e for e in n.events if e["kind"] == "ask"][-1]
check("a plan request without text still asks the owner", odd.get("plan") is True and odd["plan_text"] == "" and not gp4)
n.answer(odd["req"], False, "", "ui"); th.join(2)
n.meta["allow"] = []; n.meta["allow_until"] = {}
def plan_ask(tid, tool_event=None):
    out = {}
    if tool_event: n.emit("tool", tool_id=tid, name="ExitPlanMode", input={}, **tool_event)
    th = threading.Thread(target=lambda: out.update(n.ask("ExitPlanMode", PLAN, tid)), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
    return out, th, [e for e in n.events if e["kind"] == "ask"][-1]["req"]
for flags in ((True, None), (False, 60)):
    n.meta["mode"] = "plan"; out, th, req = plan_ask("p5")
    got_rule = n.answer(req, True, "", "ui", flags[0], None, flags[1]); th.join(2)
    ans = [e for e in n.events if e["kind"] == "answer"][-1]
    check(f"approving a plan with always={flags[0]} minutes={flags[1]} creates no rule at all", got_rule is None and out["allow"] is True
          and n.meta["allow"] == [] and not n.meta.get("allow_until") and "always" not in ans and "until" not in ans)
check("the stored request does not repeat the plan text in its input", "plan" not in ([e for e in n.events if e["kind"] == "ask"][-1].get("input") or {}))
for mode in ("acceptEdits", "auto", "manual"):
    n.meta["mode"] = mode; out, th, req = plan_ask("p6"); n.answer(req, True, "", "ui"); th.join(2)
    check(f"a plan approved in a chat that is in mode {mode} leaves the mode alone", n.meta["mode"] == mode)
n.meta["mode"] = "plan"; out, th, req = plan_ask("p7", {"parent": "task1"}); n.answer(req, True, "", "ui"); th.join(2)
check("a sub-agent's plan does not take the chat itself out of plan mode", out["allow"] is True and n.meta["mode"] == "plan")
out, th, req = plan_ask("p8"); n.answer(req, True, "", "ui"); th.join(2)
try: n.answer(req, True, "", "ui"); twice = False
except ch.ChatError: twice = True
a = n.argv()
check("every start of the CLI carries the settings file with the key guard", a.count("--settings") == 1
      and "agent_guard.py" in pathlib.Path(a[a.index("--settings") + 1]).read_text(encoding="utf-8"))
check("after approval the next start of the CLI is not in plan mode, and a second answer is refused", "plan" not in n.argv() and n.meta["mode"] == "manual" and twice)
n.meta["mode"] = "plan"; out, th, req = plan_ask("p9"); n.stop(); th.join(2)
check("stopping the chat while a plan waits is a refusal and the chat stays in plan mode", out["allow"] is False and n.meta["mode"] == "plan")
out, th, req = plan_ask("p10"); n.answer(req, False, "з" * 5000, "ui"); th.join(2)
check("remarks are capped", len(out["message"]) < 2300)
long_plan = {"plan": "п" * 300}
th = threading.Thread(target=lambda: n.ask("ExitPlanMode", long_plan, "p11"), daemon=True); th.start(); settle(lambda: n.public()["waiting"] == 1)
it = [i for i in st_mod.inbox(type("F", (), {"chats": reg9})(), [], []) if i.get("plan")][-1]
check("the inbox row carries the plan's beginning as body, with an ellipsis only when cut", it["body"] == "п" * 240 + "…" and it["name"] == n.meta["title"] and "text" not in it)
n.answer(it["req"], False, "", "ui"); th.join(2)
n.meta["mode"] = "manual"
import importlib, os as _os
_os.environ.update(MOZOK_CORE="http://127.0.0.1:9", MOZOK_CHAT="x", MOZOK_CHAT_KEY="k")
cp = importlib.import_module("aihome_cc.chat_perm")
class R:
    def __init__(self, o): self.o = o
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return json.dumps(self.o).encode()
real = cp.urllib.request.urlopen
cp.urllib.request.urlopen = lambda req, timeout=0: R({"allow": True, "input": {"questions": [], "answers": {"q": "a"}}})
a1 = cp.ask_core({"tool_name": "AskUserQuestion", "input": {"questions": []}})
cp.urllib.request.urlopen = lambda req, timeout=0: R({"allow": True})
a2 = cp.ask_core({"tool_name": "Bash", "input": {"command": "ls"}})
cp.urllib.request.urlopen = real
check("the bridge returns the core's input with answers, and the original input otherwise",
      a1 == {"behavior": "allow", "updatedInput": {"questions": [], "answers": {"q": "a"}}} and a2 == {"behavior": "allow", "updatedInput": {"command": "ls"}})

from aihome_cc import i18n
raw = {"title": "Перезапуск", "nested": {"title": "Завдання"}}
check("tool input in the inbox is never run through the translator", i18n.localize({"inbox": [{"kind": "ask", "input": raw}]}, "en")["inbox"][0]["input"] is raw)

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
