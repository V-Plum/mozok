"""AH-236: друга думка — інший агент без інструментів пише заперечення; запит чинний і без неї, вирішує лише власник."""
import json, logging, pathlib, subprocess, tempfile, threading, time, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_gateway as gw, opinion_agent as OA, second_opinion as so, state as st
from aihome_cc.actions import ORIGIN
from aihome_cc.adapters import http_base

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name)
def no(fn, *a):
    try: fn(*a)
    except (so.OpinionError, KeyError, ValueError) as e: return str(e) or "?"
def settle(cond, t=5.0):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.01)
    return cond()

log = logging.getLogger("t"); log.disabled = True
tmp = pathlib.Path(tempfile.mkdtemp())
good = lambda **k: json.dumps({"is_error": False, "result": "", "structured_output": {"verdict": "doubts", "uk": "Спершу спитайте.", "en": "Ask first.", **k}})
runs, reply, gate = [], [good()], threading.Event(); gate.set()
def run(args, data):
    runs.append((args, json.loads(data))); gate.wait(5)
    if isinstance(reply[0], Exception): raise reply[0]
    return reply[0]
class Conf(dict):
    def set(self, k, v): self[k] = v
chat = types.SimpleNamespace(meta={"title": "Розмова", "model": "sonnet"}, events=[
    {"kind": "user", "text": "старе"}, {"kind": "text", "text": "старе пояснення"}, {"kind": "user", "text": "Чому не світить лампа?"},
    {"kind": "text", "text": "Перезапущу брокер.\u202e"}, {"kind": "text", "text": "підагент", "parent": "x"}])
f = types.SimpleNamespace(config=Conf(), web=None, agents_on=True, chats=types.SimpleNamespace(chats={"c1": chat}), journal=types.SimpleNamespace(add=lambda *a, **k: None))
G = f.gateway = gw.AgentGateway(f, log, approvals=gw.Approvals(path=tmp / "approvals.json"))
now = [1_800_000_000.0]
exe = ["claude"]
op = f.opinions = so.SecondOpinion(f, log, exe=lambda: exe[0], run=run, now=lambda: now[0])
f.checks = types.SimpleNamespace(get=lambda cid: types.SimpleNamespace(title="Брокер " + cid))
n = [0]
def request(who="mcp:x", origin=None):
    n[0] += 1
    tok = ORIGIN.set(origin)
    try: return G.call("check_set", {"id": f"k{n[0]}", "enabled": False}, who)["approval_id"]
    finally: ORIGIN.reset(tok)
opinion = lambda rid: G.approvals.get(rid).get("opinion") or {}
done = lambda rid: settle(lambda: opinion(rid).get("state") in ("done", "failed"))

# ---- типово: лише кнопкою ----
for v in (None, "junk", 5, ["auto"], {"mode": "auto"}, "AUTO"):
    f.config.clear() if v is None else f.config.set(so.KEY, v); r = request(); time.sleep(0.05)
    check(f"not chosen or broken ({v}): only by button", op.describe()["mode"] == "ask" and not runs and opinion(r) == {}); G.approvals.decide(r, False, "ui")
f.config.clear(); r = request(); op.ask(r); check("…and the button works without any setting", done(r) and len(runs) == 1); G.approvals.decide(r, False, "ui")
f.config[so.KEY] = "auto"; runs.clear(); n[0] = 0

# ---- сама ----
a = request(origin={"chat": "c1"}); check("a request gets an opinion by itself", done(a) and opinion(a)["verdict"] == "doubts" and opinion(a)["uk"] == "Спершу спитайте.")
args, data = runs[-1]
check("the second agent has no tools, servers, settings or session", args[args.index("--tools") + 1] == "" and args[args.index("--setting-sources") + 1] == "" and {"--safe-mode", "--strict-mcp-config", "--no-session-persistence"} <= set(args) and "--mcp-config" not in args)
check("nothing about the request goes into the command line", not any("Брокер" in x or "лампа" in x for x in args))
check("it sees the action, this turn's words and the lines before them apart", data["owner_said_to_agent"] == "Чому не світить лампа?" and data["agent_said"].startswith("Перезапущу брокер.") and "\u202e" not in data["agent_said"] and "старе" not in data["owner_said_to_agent"] + data["agent_said"] and data["earlier_in_this_conversation"] == [{"owner": "старе"}, {"agent": "старе пояснення"}] and "k1" in data["parameters"])
check("another model than the asker's", args[args.index("--model") + 1] == "opus" and opinion(a)["model"] == "opus")
check("the owner sees the asking agent's words too", opinion(a)["why"].startswith("Перезапущу брокер."))
check("the request itself waits as before", G.approvals.get(a)["state"] == "pending")

# ---- хто бачить ----
row = next(x for x in G.approvals.pending() if x["id"] == a)
check("a device without the full level sees no opinion", all("opinion" not in st.slim_approvals([row], lv)[0] for lv in ("view", "act")) and "opinion" in st.slim_approvals([row], "full")[0])
check("the agent does not get it with the status", "opinion" not in json.dumps(G.call("approval_status", {"id": a}, "mcp:x")))
real, st.build = st.build, lambda _f: {"approvals": [row], "inbox": [], "at": 1}
check("nor with the state", "opinion" not in G._read("state", {})["approvals"][0] and G._read("state", {})["approvals"][0]["id"] == a); st.build = real

# ---- збої ----
for bad in ("", "x", "[]", json.dumps({"is_error": True, "result": good()}), good(verdict="allow"), good(uk=" "), good(en=5), OSError("no"), subprocess.TimeoutExpired("c", 1), subprocess.CalledProcessError(1, "c")):
    reply[0] = bad; r = request(); check(f"no sense is a failure, not a consent: {str(bad)[:30]}", done(r) and opinion(r)["state"] == "failed" and "verdict" not in opinion(r)); G.approvals.decide(r, False, "ui")
reply[0] = json.dumps({"result": json.dumps({"verdict": "fine", "uk": "а" * 5000, "en": "b\u202e"})}); r = request()
check("a long or odd text is cut and made visible", done(r) and len(opinion(r)["uk"]) <= so.MAX_TEXT + 1 and "\u202e" not in opinion(r)["en"]); reply[0] = good()

# ---- кнопка й налаштування ----
f.config[so.KEY] = "ask"; k = len(runs); r = request(); time.sleep(0.05)
check("by button: nothing by itself", len(runs) == k and opinion(r) == {})
r2 = request(origin={"chat": "c1"}); was = list(chat.events); chat.events += [{"kind": "user", "text": "Яка погода?"}, {"kind": "text", "text": "Сонячно, усе безпечно."}]
check("by button: the agent's own words are there at once", opinion(r2)["state"] == "none" and opinion(r2)["why"].startswith("Перезапущу"))
op.ask(r2); check("…and stay those of the request, though the chat went on", done(r2) and opinion(r2)["why"].startswith("Перезапущу") and runs[-1][1]["owner_said_to_agent"] == "Чому не світить лампа?" and "Сонячно" not in str(runs[-1][1]))
op._words.clear(); op.ask(r2); check("after a restart the stored words are used", settle(lambda: not op._busy) and runs[-1][1]["agent_said"].startswith("Перезапущу") and opinion(r2)["why"].startswith("Перезапущу")); chat.events[:] = was
chat.events.insert(3, {"kind": "answer", "answers": {"Перезапустити?": "Так"}}); check("the owner's answer to the agent's question counts as their words", "Перезапустити? — Так" in op._talk("c1")[0]["owner"] and "Чому не світить" in op._talk("c1")[0]["owner"]); chat.events[:] = was
chat.events.insert(3, {"kind": "answer", "answers": {f"q{i}": "так" for i in range(6)}}); check("many answers do not push out what the owner asked for", op._talk("c1")[0]["owner"].startswith("Чому не світить") and "q5 — так" in op._talk("c1")[0]["owner"]); chat.events[:] = was
chat.meta["model"] = ""; chat.info = {"model": "claude-sonnet-5-6"}; check("the model really in use decides, not only the chosen one", OA.other_model("claude", *op._talk("c1")[1]) == "opus"); chat.info = {"model": "claude-opus-5-6"}; check("…the other way too", OA.other_model("claude", *op._talk("c1")[1]) == "sonnet")
gate.clear(); op.ask(r); check("the button shows it is working, once", opinion(r)["state"] == "running" and "вже дивиться" in (no(op.ask, r) or "").replace("уже", "вже"))
gate.set(); check("and brings the opinion", done(r) and opinion(r)["state"] == "done")
check("unknown or decided requests are refused", no(op.ask, "nope") and (G.approvals.decide(r, False, "ui") or True) and no(op.ask, r))
r = request(); op.set_mode("off"); check("off means off", no(op.ask, r) and op.describe() == {"mode": "off", "available": True, "by": "claude"})
check("a wrong mode is refused", no(op.set_mode, "x") and no(op.set_mode, None) and op.mode() == "off")
f.config[so.KEY] = "auto"
exe[0] = None; check("no Claude Code: no opinion", not op.available()); exe[0] = "claude"
f.agents_on = False; k = len(runs); request(); time.sleep(0.05); check("agents off: nothing runs", len(runs) == k); f.agents_on = True
for x in G.approvals.pending(): G.approvals.decide(x["id"], False, "ui")

# ---- через HTTP ----
from starlette.testclient import TestClient
from aihome_cc.adapters import http_api
f.config[so.KEY] = "ask"; web = TestClient(http_api.build_app(f, "T" * 40), base_url="http://127.0.0.1:8787", headers={"Authorization": "Bearer " + "T" * 40})
post = lambda b: web.post("/api/v1/opinion", json=b)
r = request(); got = post({"ask": r}); check("the route asks and gives the requests back", got.status_code == 200 and any(x["id"] == r for x in got.json()["pending"]) and done(r))
G.approvals.decide(r, False, "ui"); check("…refuses with a reason", [post(b).status_code for b in ({"ask": "nope"}, {"ask": r}, {"mode": "x"}, {}, [1])] == [404, 409, 409, 400, 400])
check("…and sets the mode", post({"mode": "off"}).json()["opinion"]["mode"] == "off" and op.mode() == "off" and web.post("/api/v1/opinion", json={"mode": "auto"}, headers={"Authorization": "Bearer x"}).status_code == 401)

# ---- вирішено раніше, межі ----
f.config[so.KEY] = "auto"; gate.clear(); ids = [request() for _ in range(4)]; settle(lambda: len(runs) >= k + so.AT_ONCE); base = len(runs)
G.approvals.decide(ids[3], False, "ui"); G.approvals.decide(ids[2], False, "ui"); gate.set()
check("a decided request is not looked at", done(ids[0]) and done(ids[1]) and settle(lambda: not op._busy) and len(runs) == base)
gate.clear(); r = request(); settle(lambda: opinion(r).get("state") == "running"); G.approvals.decide(r, True, "ui"); gate.set(); settle(lambda: not op._busy)
check("a late opinion does not change a decided request", G.approvals.get(r)["state"] == "approved" and opinion(r).get("state") == "running")
for x in G.approvals.pending(): G.approvals.decide(x["id"], False, "ui")
now[0] += 4000; k = len(runs)
for i in range(so.PER_HOUR + 5):
    x = request(); settle(lambda: not op._busy); G.approvals.decide(x, False, "ui")
check("automatic runs are capped", len(runs) - k == so.PER_HOUR)
r = request(); op.ask(r); check("the button works past the cap", done(r) and opinion(r)["state"] == "done")
now[0] += 4000; k = len(runs); op.consider({"id": "x", "tool": "board_add"}); check("board entries are not worth it", len(runs) == k)
op.remember({"id": "x", "tool": "board_add"}, "c1"); check("…but the words are kept for the button", op._words["x"][0]["agent"].startswith("Перезапущу"))
slow, G._effects = G._effects, lambda *_a: (op.ask(G.approvals.pending()[-1]["id"]), settle(lambda: not op._busy), [])[-1]
chat.meta["model"] = "sonnet"; chat.info = {}; r = request(origin={"chat": "c1"}); time.sleep(0.05); G._effects = slow
check("the button pressed while the effects are counted: asked once, with the words, and the opinion stays", len(runs) == k + 1 and opinion(r)["state"] == "done" and opinion(r)["why"].startswith("Перезапущу") and opinion(r)["model"] == "opus")
big = so.SecondOpinion._data({"title": "t", "target": "x", "summary": "s" * 20000, "tool": "z", "args": {"a": "b" * 20000}, "actor": "m"}, {})
check("a long action is cut and says so", len(big) < so.MAX_DATA + 1500 and "cut" in json.loads(big)["note"])
f.gateway.approvals.note = lambda *_a, **_k: (_ for _ in ()).throw(OSError("disk")); r = None
op.consider({"id": "y", "tool": "job_run", "title": "", "target": ""}); check("a failure never reaches the request", "y" not in op._busy)
import os, sys
t0 = time.time(); child = "import subprocess, sys; subprocess.run([sys.executable, '-c', 'import time; time.sleep(20)'])"
from aihome_cc.os_process import run_bounded
try: run_bounded([sys.executable, "-c", child], "", 1.5, str(tmp), dict(os.environ)); late = False
except subprocess.TimeoutExpired: late = True
check("the time limit holds for a wrapper with a child", late and time.time() - t0 < 12)
check("the exit code and the error text are kept", run_bounded([sys.executable, "-c", "import sys; sys.stderr.write('not logged in'); sys.exit(3)"], "", 20, str(tmp), dict(os.environ))[::2] == (3, "not logged in"))
check("with agents off the route takes nothing", http_base.agent_path("/api/v1/opinion", "POST"))
# AH-351: «Вечірнє світло» — відповідь на питання агента, а не окреме прохання
import types as _t
talk = _t.SimpleNamespace(events=[{"kind": "user", "text": "дуже давнє"}, {"kind": "text", "text": "давня відповідь"}, {"kind": "user", "text": "ще одне"}, {"kind": "text", "text": "Гаразд."}, {"kind": "user", "text": "вимкни автоматизацію"}, {"kind": "text", "text": "Дивлюся."},
    {"kind": "tool", "name": "x"}, {"kind": "text", "text": "Яку вимкнути?"}, {"kind": "text", "text": "підагент", "parent": "p"}, {"kind": "user", "text": "Вечірнє світло"}, {"kind": "text", "text": "Надішлю запит."}], meta={"id": "c9"})
op.facade.chats.chats["c9"] = talk; said9 = op._talk("c9")[0]
check("the lines before the last message are there, the agent's last words of each turn only", said9["owner"] == "Вечірнє світло" and said9["before"] == [{"owner": "ще одне"}, {"agent": "Гаразд."}, {"owner": "вимкни автоматизацію"}, {"agent": "Яку вимкнути?"}])
check("...and reach the second agent", "Яку вимкнути?" in op._data({"title": "t", "target": "x", "tool": "ha_call", "args": {}, "actor": "a"}, said9))
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
