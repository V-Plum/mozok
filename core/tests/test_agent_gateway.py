"""Тести шлюзу агентів і запитів на схвалення (AH-164). Фасад — заступник: нічого справжнього не запускається."""
import sys, json, logging, pathlib, tempfile, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import agent_gateway as g, approvals as aq, i18n
from aihome_cc.actions import ActionError

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

def refused(fn, *a, part=""):
    try:
        fn(*a)
    except g.GatewayError as e:
        return part in str(e)
    return False

tmp = pathlib.Path(tempfile.mkdtemp())
clock = [1000.0]
ran = []                                   # усе, що «виконалось»

class Actions:
    A = [{"id": "safe.one", "title": "Безпечна", "risk": "safe", "summary": "s", "target": ""},
         {"id": "plex.restart", "title": "Перезапустити Plex", "risk": "confirm", "summary": "Plex зупиниться", "target": "Plex"},
         {"id": "boom", "title": "Небезпечна", "risk": "dangerous", "summary": "d", "target": "X"},
         {"id": "bad", "title": "Відмовна", "risk": "safe", "summary": "", "target": ""}]
    def list(self): return [dict(a) for a in self.A]
    def run(self, aid, actor, params=None, confirmed=False):
        a = next(a for a in self.A if a["id"] == aid)
        if a["risk"] != "safe" and not confirmed: raise PermissionError
        ran.append(("action", aid, params, actor))
        return {"ok": aid != "bad", "result": "готово" if aid != "bad" else "не вийшло"}

class Jobs:
    J = [{"id": "j.safe", "title": "Збір", "summary": "", "risk": "safe"},
         {"id": "j.conf", "title": "Бекап", "summary": "Запуститься бекап", "risk": "confirm"},
         {"id": "j.dang", "title": "Ребут", "summary": "", "risk": "dangerous"}]
    def list(self): return [dict(j) for j in self.J]
    def run_now(self, jid): ran.append(("job", jid)); return "Завдання запущено."
    def set_paused(self, jid, p): ran.append(("pause", jid, p))
    def log_tail(self, jid, lines):
        if jid not in [j["id"] for j in self.J]: raise KeyError(jid)
        return f"log {jid} {lines}"

class Journal:
    def __init__(self): self.rows = []
    def add(self, actor, action, okk, result, params=None): self.rows.append((actor, action, okk, result)); return {"ok": okk, "result": result}
    def tail(self, n): return self.rows[-n:]

class Checks:
    def get(self, cid):
        if cid != "frigate": raise KeyError(cid)
        return types.SimpleNamespace(id="frigate", title="Frigate", public=lambda: {"id": "frigate", "title": "Frigate"})
    def all(self): return [self.get("frigate")]
    def enabled(self, cid): return True
    def set_enabled(self, cid, on): ran.append(("check", cid, on))

class Agents:
    def __init__(self): self.sent = []
    def describe(self):
        return {"sessions": [{"id": "jarvis", "title": "Jarvis", "provider": "claude", "alive": True, "status": {"working": True, "model": {"name": "Opus"}}},
                             {"id": "t2", "title": "Спить", "provider": "claude", "alive": False}]}
    def _call(self, path, body=None, timeout=6.0): self.sent.append((path, body))

class Tg:
    def _app_token(self): return ""
    def __init__(self): self.msgs = []
    def send(self, text): self.msgs.append(text)

cfg = {}
f = types.SimpleNamespace(actions=Actions(), jobs=Jobs(), journal=Journal(), checks=Checks(), agents=Agents(), telegram=Tg(),
                          config=types.SimpleNamespace(get=lambda k, d=None: cfg.get(k, d)),
                          set_mute=lambda m: ran.append(("mute", m)), run_engine_now=lambda n: ran.append(("engine", n)),
                          telemetry=lambda: {"watchdog": {"checks": {"frigate": {"ok": True}}}})
store = tmp / "approvals.json"
ap = g.Approvals(store, ttl=900, now=lambda: clock[0])
rules = g.Rules(tmp / "rules.json")
gw = g.AgentGateway(f, logging.getLogger("t"), ap, rules)
g.time.sleep = lambda s: None

# ---- каталог і читання ----
names = [t["name"] for t in gw.tools()]
check("catalogue", "action_run" in names and "state" in names and all(t["description"] for t in gw.tools()))
check("no approve tool", not any("approve" in n or "decide" in n or "setting" in n or ("config" in n and not n.startswith("ha_config")) for n in names))
check("actions_list", len(gw.call("actions_list", None, "mcp:a")["result"]["actions"]) == 4)
check("checks_list", gw.call("checks_list", {}, "mcp:a")["result"]["checks"][0]["last"] == {"ok": True})
check("agents_list", gw.call("agents_list", {}, "mcp:a")["result"]["sessions"][0] ==
      {"id": "jarvis", "title": "Jarvis", "provider": "claude", "alive": True, "working": True, "model": "Opus"})
check("job_log clamp", gw.call("job_log", {"id": "j.safe", "lines": 9999}, "mcp:a")["result"]["log"] == "log j.safe 500")
check("job_log unknown", refused(gw.call, "job_log", {"id": "nope"}, "mcp:a"))
check("unknown tool", refused(gw.call, "rm_rf", {}, "mcp:a"))
check("extra params", refused(gw.call, "job_run", {"id": "j.safe", "force": True}, "mcp:a", part="Зайві"))
check("args not object", refused(gw.call, "job_run", [1], "mcp:a"))

# ---- safe одразу ----
r = gw.call("action_run", {"id": "safe.one"}, "mcp:a")
check("safe runs at once", r == {"status": "ok", "result": "готово"} and ran[-1][:2] == ("action", "safe.one"))
check("safe failure reaches agent", refused(gw.call, "action_run", {"id": "bad"}, "mcp:a", part="не вийшло"))
check("safe job", gw.call("job_run", {"id": "j.safe"}, "mcp:a")["status"] == "ok" and ran[-1] == ("job", "j.safe"))
check("unmute is safe", gw.call("notifications_mute", {"minutes": None}, "mcp:a")["status"] == "ok" and ran[-1] == ("mute", None))
check("check on is safe", gw.call("check_set", {"id": "frigate", "enabled": True}, "mcp:a")["status"] == "ok" and ("check", "frigate", True) in ran)
check("unpause safe job is safe", gw.call("job_pause", {"id": "j.safe", "paused": False}, "mcp:a")["status"] == "ok")
check("unknown action", refused(gw.call, "action_run", {"id": "zzz"}, "mcp:a"))
check("unknown check", refused(gw.call, "check_set", {"id": "zzz", "enabled": True}, "mcp:a"))
check("bad minutes", refused(gw.call, "notifications_mute", {"minutes": True}, "mcp:a") and refused(gw.call, "notifications_mute", {"minutes": 99999}, "mcp:a")
      and refused(gw.call, "notifications_mute", {}, "mcp:a") is False)   # без minutes = null = зняти

# ---- dangerous ніколи ----
n = len(ran)
check("dangerous action refused", refused(gw.call, "action_run", {"id": "boom"}, "mcp:a", part="небезпечна"))
check("dangerous job refused", refused(gw.call, "job_run", {"id": "j.dang"}, "mcp:a") and refused(gw.call, "job_pause", {"id": "j.dang", "paused": False}, "mcp:a"))
check("dangerous: nothing ran, nothing pending", len(ran) == n and ap.pending() == [])
check("dangerous journaled", any(r[1].startswith("mcp.") and r[2] is False for r in f.journal.rows))

# ---- confirm → запит ----
n = len(ran)
r = gw.call("action_run", {"id": "plex.restart", "params": {"x": 1}}, "mcp:Jarvis")
rid = r["approval_id"]
check("confirm → approval_required", r["status"] == "approval_required" and r["title"] == "Перезапустити Plex" and r["target"] == "Plex")
check("nothing ran yet", len(ran) == n)
check("no telegram by default", f.telegram.msgs == [])
check("same request → same record", gw.call("action_run", {"id": "plex.restart", "params": {"x": 1}}, "mcp:Jarvis")["approval_id"] == rid and len(ap.pending()) == 1)
check("other args → other record", gw.call("action_run", {"id": "plex.restart"}, "mcp:Jarvis")["approval_id"] != rid)
check("other actor → other record", gw.call("action_run", {"id": "plex.restart", "params": {"x": 1}}, "mcp:b")["approval_id"] != rid and len(ap.pending()) == 3)
check("status pending", gw.call("approval_status", {"id": rid}, "mcp:Jarvis")["result"]["status"] == "pending")
check("persisted", any(x["id"] == rid for x in json.loads(store.read_text(encoding="utf-8"))))
check("request journaled once per record", sum(r[1] == "mcp.request" for r in f.journal.rows) == 3)

# рішення: виконується рівно збережене, один раз
rec = gw.decide(rid, True, "ui")
check("approved → done", rec["state"] == "done" and rec["ok"] is True and rec["result"] == "готово" and rec["decided_by"] == "ui")
check("exact stored args", ran[-1][:3] == ("action", "plex.restart", {"x": 1}) and "mcp:Jarvis" in ran[-1][3] and "ui" in ran[-1][3] and len(ran) == n + 1)
check("second decision refused", refused(gw.decide, rid, True, "ui") and refused(gw.decide, rid, False, "ui") and len(ran) == n + 1)

# поки запит чекав, дію перевели в небезпечні: дозвіл її вже не запускає
late = gw.call("action_run", {"id": "plex.restart", "params": {"late": 1}}, "mcp:Jarvis")["approval_id"]
Actions.A[1]["risk"] = "dangerous"
rec = gw.decide(late, True, "ui", True)
check("risk is re-read at approval: now dangerous → failed, nothing ran", rec["state"] == "failed" and "небезпечн" in rec["result"] and len(ran) == n + 1)
check("a refused action leaves no standing permission behind, and says so", rules.list() == [] and "granted" not in rec and "не збережено" in rec["result"])
Actions.A[1]["risk"] = "confirm"
late = gw.call("job_pause", {"id": "j.conf", "paused": True}, "mcp:Jarvis")["approval_id"]
Jobs.J[1]["risk"] = "dangerous"
rec = gw.decide(late, True, "ui")
check("a job that became dangerous is not paused on approval either", rec["state"] == "failed" and "небезпечн" in rec["result"] and len(ran) == n + 1)
Jobs.J[1]["risk"] = "confirm"
check("status done for agent", gw.call("approval_status", {"id": rid}, "mcp:Jarvis")["result"] == dict(
      approval_id=rid, status="done", title="Перезапустити Plex", target="Plex", expires_in_sec=0, ok=True, result="готово"))
check("after decision a repeat is a NEW request", gw.call("action_run", {"id": "plex.restart", "params": {"x": 1}}, "mcp:Jarvis")["approval_id"] != rid)

# відхилення
other = [p for p in ap.pending() if p["actor"] == "mcp:b"][0]["id"]
n = len(ran)
check("deny", gw.decide(other, False, "web:Phone")["state"] == "denied" and len(ran) == n)
try:
    gw.decide("ap_nope", True, "ui"); check("unknown id → KeyError", False)
except KeyError:
    check("unknown id → KeyError", True)

# інші інструменти з confirm
check("mute needs approval", gw.call("notifications_mute", {"minutes": 60}, "mcp:a")["status"] == "approval_required" and ("mute", 60) not in ran)
check("check pause needs approval", gw.call("check_set", {"id": "frigate", "enabled": False}, "mcp:a")["status"] == "approval_required")
check("job pause needs approval", gw.call("job_pause", {"id": "j.safe", "paused": True}, "mcp:a")["status"] == "approval_required")
check("confirm job needs approval", gw.call("job_run", {"id": "j.conf"}, "mcp:a")["status"] == "approval_required" and ("job", "j.conf") not in ran)

# написати в сесію
check("send to dead session refused", refused(gw.call, "agent_send", {"session": "t2", "text": "hi"}, "mcp:a", part="не запущена"))
check("send to unknown refused", refused(gw.call, "agent_send", {"session": "zz", "text": "hi"}, "mcp:a"))
check("send too long refused", refused(gw.call, "agent_send", {"session": "jarvis", "text": "x" * 5000}, "mcp:a"))
r = gw.call("agent_send", {"session": "jarvis", "text": "рядок 1\r\nрядок 2\x1b[2J\x03"}, "mcp:a")
srec = ap.get(r["approval_id"])
check("send: control chars stripped, full text shown", srec["args"]["text"] == "рядок 1 рядок 2 [2J" and srec["args"]["text"] in srec["summary"] and f.agents.sent == [])
gw.decide(r["approval_id"], True, "ui")
check("send executed after approval", f.agents.sent == [("/sessions/jarvis/input", {"data": "рядок 1 рядок 2 [2J"}), ("/sessions/jarvis/input", {"data": "\r"})])

# виконання після дозволу впало → failed, текст агентові
f.jobs.run_now = lambda jid: (_ for _ in ()).throw(RuntimeError("schtasks: відмовлено"))
jr = [p for p in ap.pending() if p["tool"] == "job_run"][0]["id"]
rec = gw.decide(jr, True, "ui")
check("failed execution", rec["state"] == "failed" and rec["ok"] is False and "відмовлено" in rec["result"])

# ---- термін дії ----
r = gw.call("notifications_mute", {"minutes": 0}, "mcp:c")
clock[0] += 901
check("expired", ap.get(r["approval_id"])["state"] == "expired" and refused(gw.decide, r["approval_id"], True, "ui") and ("mute", 0) not in ran)
check("pending empty after expiry", ap.pending() == [])

# ---- межа кількості ----
for i in range(aq.MAX_PENDING):
    gw.call("notifications_mute", {"minutes": i + 1}, "mcp:flood")
check("flood limited", refused(gw.call, "notifications_mute", {"minutes": 500}, "mcp:flood", part="Забагато") and len(ap.pending()) == aq.MAX_PENDING)

# ---- Telegram лише за налаштуванням ----
clock[0] += 901
cfg["approvals.telegram"] = True
gw.call("action_run", {"id": "plex.restart"}, "mcp:Jarvis")
gw.call("action_run", {"id": "plex.restart"}, "mcp:Jarvis")
check("telegram once when enabled", len(f.telegram.msgs) == 1 and "Plex" in f.telegram.msgs[0])
f.telegram.send = lambda t: (_ for _ in ()).throw(RuntimeError("no net"))
check("telegram failure does not break the request", gw.call("job_run", {"id": "j.conf"}, "mcp:Jarvis")["status"] == "approval_required")

# ---- перезапуск ядра ----
p1 = ap.pending()[0]["id"]
raw = json.loads(store.read_text(encoding="utf-8"))
stuck = dict(raw[-1], id="ap_stuck", state="approved")
store.write_text(json.dumps(raw + [stuck], ensure_ascii=False), encoding="utf-8")
ap2 = g.Approvals(store, ttl=900, now=lambda: clock[0])
check("pending survives restart", any(p["id"] == p1 for p in ap2.pending()))
check("approved-but-not-run → failed, not re-run", ap2.get("ap_stuck")["state"] == "failed" and "не розпочато" in ap2.get("ap_stuck")["result"])
# AH-260: дію вже було розпочато — «не вдалося» було б неправдою
begun = dict(raw[-1], id="ap_begun", state="approved", started=5.0)
store.write_text(json.dumps(raw + [stuck, begun], ensure_ascii=False), encoding="utf-8")
ap3 = g.Approvals(store, ttl=900, now=lambda: clock[0])
r3 = ap3.get("ap_begun")
check("started-but-not-finished → unknown, says so, is not re-run", r3["state"] == "unknown" and r3["ok"] is None and "невідомо" in r3["result"] and ap3.get("ap_stuck")["state"] == "failed"
      and [x["id"] for x in ap3.interrupted] == ["ap_stuck", "ap_begun"])
n_j = len(f.journal.rows)
gw3 = g.AgentGateway(f, logging.getLogger("t"), ap3, g.Rules(store.with_name("r3.json")))
rows3 = f.journal.rows[n_j:]
check("both are journalled at start, once, with the right mark", [(r[1], r[2]) for r in rows3] == [("mcp.interrupted", False), ("mcp.interrupted", None)] and ap3.interrupted == []
      and i18n.tr(rows3[1][3], "en").startswith("Request from ") and "unknown" in i18n.tr(rows3[1][3], "en"))
check("the agent is told the truth", gw3.call("approval_status", {"id": "ap_begun"}, "mcp:Jarvis")["result"]["status"] == "unknown")
check("a third start changes nothing", g.Approvals(store, ttl=900, now=lambda: clock[0]).interrupted == [])
check("the unknown one says when it had started, in both languages", "(розпочато о " in r3["result"] and "(started at " in i18n.tr(r3["result"], "en")
      and "(started at " in i18n.tr(rows3[1][3], "en"))
# позначка «почато» не записалась — дія не починається, і в пам'яті позначки теж немає
ap4 = g.Approvals(tmp / "ap4.json", ttl=900, now=lambda: clock[0])
gw4 = g.AgentGateway(f, logging.getLogger("t"), ap4, g.Rules(tmp / "r4.json"))
rq4 = gw4.call("job_run", {"id": "j.conf"}, "mcp:Jarvis")
real_save, n_ran = ap4._save, len(ran)
def save4():
    if any(x.get("started") for x in ap4._items): raise OSError("диск повний")
    real_save()
ap4._save = save4
out4 = gw4.decide(rq4["approval_id"], True, "ui")
ap4._save = real_save
check("a «started» mark that cannot be written: the action does not start, the request fails with a plain reason, no mark stays in memory",
      out4["state"] == "failed" and aq.BEGIN_FAILED in out4["result"] and len(ran) == n_ran and "started" not in ap4.get(rq4["approval_id"])
      and "Try again" in i18n.tr(aq.BEGIN_FAILED, "en"))
seen_on_disk = []
ap3.begin_ = ap3.begin
def begin(rid): ap3.begin_(rid); seen_on_disk.append(next(x for x in json.loads(store.read_text(encoding="utf-8")) if x["id"] == rid).get("started"))
ap3.begin = begin
rq = gw3.call("job_run", {"id": "j.conf"}, "mcp:Jarvis"); gw3.decide(rq["approval_id"], True, "ui")
check("«started» is on disk before the action runs", len(seen_on_disk) == 1 and seen_on_disk[0] is not None and ap3.get(rq["approval_id"])["state"] in ("done", "failed"))
store.write_text("{broken", encoding="utf-8")
check("broken store → empty", g.Approvals(store).pending() == [])

# ---- історія обрізається ----
ap3 = g.Approvals(tmp / "h.json", ttl=900, now=lambda: clock[0])
for i in range(aq.KEEP_DECIDED + 8):
    rec, new = ap3.request("a", "t", {"i": i}, "T", "x", "", "confirm"); ap3.decide(rec["id"], False, "ui")
check("history trimmed", len(ap3.recent(999)) == aq.KEEP_DECIDED and ap3.recent(1)[0]["args"] == {"i": aq.KEEP_DECIDED + 7})

# ---- сталі дозволи (AH-168) ----
f.telegram.send = lambda t: None
clock[0] += 901
n = len(ran)
r = gw.call("action_run", {"id": "plex.restart"}, "mcp:Jarvis")
check("request carries a rule", ap.get(r["approval_id"])["rule"]["key"] == "action_run:plex.restart")
check("always needs approve", refused(gw.decide, r["approval_id"], False, "ui", True) and ap.get(r["approval_id"])["state"] == "pending" and rules.list() == [])
rec = gw.decide(r["approval_id"], True, "ui", True)
check("always: runs this request and stores the rule", rec["state"] == "done" and len(ran) == n + 1 and [x["key"] for x in rules.list()] == ["action_run:plex.restart"])
r = gw.call("action_run", {"id": "plex.restart"}, "mcp:other")
check("rule: runs at once for any agent", r == {"status": "ok", "result": "готово"} and "сталий дозвіл" in ran[-1][3] and ap.pending() == [])
check("rule does not cover other actions", gw.call("job_run", {"id": "j.conf"}, "mcp:a")["status"] == "approval_required")
f.actions.A[1]["risk"] = "dangerous"
check("rule never opens a dangerous action", refused(gw.call, "action_run", {"id": "plex.restart"}, "mcp:a", part="небезпечна"))
f.actions.A[1]["risk"] = "confirm"
r = gw.call("agent_send", {"session": "jarvis", "text": "hi"}, "mcp:a")
check("no rule for agent_send", ap.get(r["approval_id"])["rule"] is None and refused(gw.decide, r["approval_id"], True, "ui", True, part="щоразу")
      and ap.get(r["approval_id"])["state"] == "pending")
gw.decide(r["approval_id"], False, "ui")
r = gw.call("notifications_mute", {"minutes": 30}, "mcp:a"); gw.decide(r["approval_id"], True, "ui", True)
check("mute rule covers any duration", gw.call("notifications_mute", {"minutes": 0}, "mcp:a")["status"] == "ok" and ran[-1] == ("mute", 0))
r = gw.call("check_set", {"id": "frigate", "enabled": False}, "mcp:a")
check("check pause rule key", ap.get(r["approval_id"])["rule"]["key"] == "check_pause:frigate")
r2 = gw.call("job_pause", {"id": "j.safe", "paused": True}, "mcp:a")
check("job pause rule key", ap.get(r2["approval_id"])["rule"]["key"] == "job_pause:j.safe")
check("rules survive restart", g.Rules(tmp / "rules.json").has("action_run:plex.restart"))
check("describe has rules", len(gw.describe()["rules"]) == 2)
gw.revoke("action_run:plex.restart", "ui")
check("revoked → asks again", gw.call("action_run", {"id": "plex.restart"}, "mcp:other")["status"] == "approval_required")
try:
    gw.revoke("nope", "ui"); check("revoke unknown → KeyError", False)
except KeyError:
    check("revoke unknown → KeyError", True)
check("rule journaled", sum(r[1] == "mcp.rule" for r in f.journal.rows) == 3)

# ---- токен агента ----
g.TOKEN_FILE = tmp / "agent_token"
t1 = g.load_agent_token()
check("agent token created and stable", len(t1) >= 32 and g.load_agent_token() == t1)

# ---- AH-240: тимчасові дозволи ----
t_rules = g.Rules(tmp / "rules240.json", now=lambda: clock[0])
gw2 = g.AgentGateway(f, logging.getLogger("t"), ap, t_rules)
r = gw2.call("job_pause", {"id": "j.safe", "paused": True}, "mcp:a")
check("minutes never come with always, need approve and a sane range", refused(gw2.decide, r["approval_id"], True, "ui", True, 60)
      and refused(gw2.decide, r["approval_id"], False, "ui", False, 60) and refused(gw2.decide, r["approval_id"], True, "ui", False, 0)
      and refused(gw2.decide, r["approval_id"], True, "ui", False, 100000) and refused(gw2.decide, r["approval_id"], True, "ui", False, True)
      and refused(gw2.decide, r["approval_id"], True, "ui", False, 60.0) and t_rules.list() == [] and ap.get(r["approval_id"])["state"] == "pending")
t0 = clock[0]
rec = gw2.decide(r["approval_id"], True, "ui", False, 60)
check("a one-hour permission is stored with its end time and journaled as temporary", t_rules.list()[0]["until"] == t0 + 3600 and any("на 60 хв" in row[3] for row in f.journal.rows[-4:])
      and rec["granted"] == {"until": t0 + 3600})
check("while it lasts the action runs without asking and is labelled temporary", gw2.call("job_pause", {"id": "j.safe", "paused": False}, "mcp:b")["status"] == "ok")
check("it covers only that very action", t_rules.has("job_pause:j.safe") and not t_rules.has("job_pause:j.other") and not t_rules.has("action_run:plex.restart")
      and t_rules.temporary("job_pause:j.safe") and not rules.temporary("action_run:plex.restart"))
t_rules.add({"key": "job_pause:j.safe", "title": "t", "target": "x"}, "ui", 10)
check("a shorter temporary permission does not shorten it", t_rules.list()[0]["until"] == t0 + 3600)
clock[0] += 3601
check("after the hour it is gone and the agent asks again", t_rules.list() == [] and gw2.call("job_pause", {"id": "j.safe", "paused": True}, "mcp:a")["status"] == "approval_required"
      and json.loads((tmp / "rules240.json").read_text(encoding="utf-8")) == [])
t_rules.add({"key": "k", "title": "t", "target": "x"}, "ui", 5); t_rules.add({"key": "k", "title": "t", "target": "x"}, "web:P")
check("a permanent permission replaces a temporary one, and a later temporary one does not weaken it", "until" not in t_rules.list()[0] and t_rules.list()[0]["by"] == "web:P")
t_rules.add({"key": "k", "title": "t", "target": "x"}, "ui", 5); clock[0] += 9999
check("permanent stays", t_rules.has("k"))
(tmp / "bad240.json").write_text(json.dumps([{"key": "a", "title": "t", "target": "x", "until": "soon"}, {"key": "b", "title": "t", "target": "x", "until": 0},
    {"key": "c", "title": "t", "target": "x", "until": None}, {"key": "d", "title": "t", "target": "x", "until": clock[0] + 10 * 86400},
    {"key": "e", "title": "t", "target": "x", "until": clock[0] - 5}, {"key": "f", "title": "t", "target": "x", "until": clock[0] + 600},
    {"key": "g", "title": "t", "target": "x"}]), encoding="utf-8")
bad = g.Rules(tmp / "bad240.json", now=lambda: clock[0])
check("a broken, expired or impossibly long end time never makes a permission, let alone a permanent one",
      [x["key"] for x in bad.list()] == ["f", "g"] and not any(bad.has(k) for k in "abcde"))
clock[0] -= 100000
check("a clock set far back does not revive or stretch a temporary permission", [x["key"] for x in bad.list()] == ["g"])
clock[0] += 100000
r = gw2.call("job_pause", {"id": "j.safe", "paused": True}, "mcp:a"); gw2.decide(r["approval_id"], True, "ui", False, 30)
n_j = len(f.journal.rows); gw2.revoke("job_pause:j.safe", "ui")
check("revoking a temporary permission is journaled as such and the agent asks again", "тимчасовий" in f.journal.rows[-1][3] and len(f.journal.rows) == n_j + 1
      and gw2.call("job_pause", {"id": "j.safe", "paused": True}, "mcp:a")["status"] == "approval_required")

# AH-209: вхідна скринька власника (назви розмов, дані інструментів, слова агентів) агентам не віддається
_build = g.state_mod.build
g.state_mod.build = lambda fac: {"state": "ok", "approvals": [], "inbox": [{"kind": "ask", "input": {"command": "secret"}}]}
got = gw._read("state", {})
g.state_mod.build = _build
check("the state tool does not hand the owner's inbox to agents", "inbox" not in got and got["state"] == "ok")

# ---- AH-244: доручення мають окремий перелік сталих дозволів ----
er_rules = g.Rules(tmp / "rules244.json"); ap5 = g.Approvals(tmp / "ap244.json", ttl=900, now=lambda: clock[0])
gw5 = g.AgentGateway(f, logging.getLogger("t"), ap5, er_rules)
er_rules.add({"key": "action_run:plex.restart", "title": "Перезапустити", "target": "Plex"}, "ui")
n = len(ran)
check("an ordinary agent uses the standing permission", gw5.call("action_run", {"id": "plex.restart"}, "mcp:Jarvis")["status"] == "ok" and len(ran) == n + 1)
r = gw5.call("action_run", {"id": "plex.restart"}, "mcp:Доручення", errand=True)
check("an errand does not: nobody is there to watch, so the same action becomes a request", r["status"] == "approval_required" and len(ran) == n + 1
      and ap5.get(r["approval_id"])["actor"] == "mcp:Доручення")
check("safe actions and reads stay as they are for an errand", gw5.call("jobs_list", {}, "mcp:Доручення", errand=True)["status"] == "ok"
      and gw5.call("check_set", {"id": "frigate", "enabled": True}, "mcp:Доручення", errand=True)["status"] == "ok")
gw5.decide(r["approval_id"], False, "ui")
row = gw5.rule_errands("action_run:plex.restart", True, "ui")
check("the owner marks the permission for errands: journaled, saved, shown in the list", row["errands"] is True and er_rules.list()[0]["errands"] is True
      and g.Rules(tmp / "rules244.json").has("action_run:plex.restart", True) and "у дорученнях" in f.journal.rows[-1][3])
check("now the errand runs it at once", gw5.call("action_run", {"id": "plex.restart"}, "mcp:Доручення", errand=True)["status"] == "ok" and "plex.restart" in str(ran[-1]))
gw5.rule_errands("action_run:plex.restart", False, "ui")
check("unmarked again: the errand asks, other agents do not", gw5.call("action_run", {"id": "plex.restart"}, "mcp:Доручення", errand=True)["status"] == "approval_required"
      and "errands" not in er_rules.list()[0] and gw5.call("action_run", {"id": "plex.restart"}, "mcp:Jarvis")["status"] == "ok")
try: gw5.rule_errands("nope", True, "ui"); check("an unknown permission cannot be marked", False)
except KeyError: check("an unknown permission cannot be marked", True)
er_rules._items[0]["errands"] = "yes"
check("a garbled mark in the file is not a mark", not er_rules.has("action_run:plex.restart", True))
er_rules._items[0].pop("errands")
keep_save = er_rules._save
def no_save(): raise OSError("disk")
er_rules._save = no_save
try: er_rules.set_errands("action_run:plex.restart", True); check("a mark that could not be saved is an error", False)
except OSError: check("a mark that could not be saved is an error", True)
check("and it does not stay in memory either", not er_rules.has("action_run:plex.restart", True))
er_rules._save = keep_save
er_rules.set_errands("action_run:plex.restart", True); er_rules._save = no_save
try: er_rules.set_errands("action_run:plex.restart", False)
except OSError: pass
check("a mark that could not be removed stays, as on disk", er_rules.has("action_run:plex.restart", True))
er_rules._save = keep_save
tr = g.Rules(tmp / "rules244t.json")
tr.add({"key": "k:1", "title": "T", "target": "X"}, "ui", minutes=60)
tr.set_errands("k:1", True)
check("a timed permission can be marked for errands too", tr.has("k:1", True))
tr.add({"key": "k:1", "title": "T", "target": "X"}, "ui", minutes=120)
check("a longer term keeps the mark", tr.has("k:1", True))
tr.add({"key": "k:1", "title": "T", "target": "X"}, "ui")
check("made permanent, it loses the mark: errands get a permanent permission only by a separate tick", tr.has("k:1") and not tr.has("k:1", True) and not tr.temporary("k:1"))
for uk in ("Дозвіл агентам тепер діє й у дорученнях: Перезапустити — Plex", "Дозвіл агентам у дорученнях більше не діє: Перезапустити — Plex"):
    check("English for: " + uk[:30], i18n.tr(uk, "en") != uk)

# ---- AH-287: печатка сталих дозволів ----
from aihome_cc import seal as sl
class Ring:
    def __init__(self): self.d = {}; self.down = False
    def get_password(self, s, u):
        if self.down: raise RuntimeError("no keyring")
        return self.d.get((s, u))
    def set_password(self, s, u, v):
        if self.down: raise RuntimeError("no keyring")
        self.d[(s, u)] = v
ring = Ring(); rd = pathlib.Path(tempfile.mkdtemp()); rf = rd / "rules.json"
clock = [10_000.0]
def sr(r=ring): return g.Rules(rf, now=lambda: clock[0], seal=sl.Seal(None, lambda: r, "T", home="h"))
RULE = {"key": "action:a.safe", "title": "Дія", "target": "ціль"}
g.Rules(rf, now=lambda: clock[0]).add(RULE, "ui")
first = sr()
check("seal: rules from a version without the seal are kept and sealed once", first.has("action:a.safe") and not first.changed
      and [a for a, _, _ in first.notes] == ["mcp.rules.seal"] and sr().notes == [] and isinstance(json.loads(rf.read_text(encoding="utf-8")), list))
first.add({"key": "job:j1", "title": "Завдання", "target": "j1"}, "ui", minutes=30); first.set_errands("action:a.safe", True)
check("seal: adding, timing and marking for errands leave a file the next start accepts", not sr().changed and sr().has("job:j1") and sr().has("action:a.safe", errand=True))
good = rf.read_text(encoding="utf-8")
rows = json.loads(good); rows.append({"key": "ha:call:lock.unlock:lock.front", "title": "x", "target": "y", "by": "ui", "created": clock[0]})
rf.write_text(json.dumps(rows), encoding="utf-8")
bad = sr()
check("seal: a permission written into the file by hand does not act, and neither do the rest", bad.changed and bad.list() == [] and not bad.has("ha:call:lock.unlock:lock.front") and not bad.has("action:a.safe")
      and [(a, k) for a, k, _ in bad.notes] == [("mcp.rules.unsigned", False)])
rows = json.loads(good); rows[0]["errands"] = True; rows[1].pop("until"); rf.write_text(json.dumps(rows), encoding="utf-8")
check("seal: turning a timed permission into a standing one in the file is a change", sr().changed and not sr().has("job:j1"))
for text in ("{broken", "[]"):
    rf.write_text(text, encoding="utf-8")
    check("seal: a garbled or emptied file is a change: " + text[:3], sr().changed)
rf.unlink()
check("seal: a deleted file is a change", sr().changed and sr().list() == [])
jr = Journal(); gw9 = g.AgentGateway(types.SimpleNamespace(journal=jr), logging.getLogger("t"), g.Approvals(rd / "ap.json"), sr())
check("seal: the gateway tells the owner once and the window gets the mark", gw9.describe()["rules_changed"] is True and gw9.rules.notes == []
      and any("не через Mozok" in str(row) for row in jr.rows))
again = sr(); again.add(RULE, "ui")
check("seal: the owner granting a permission anew settles it", not again.changed and not sr().changed and [r["key"] for r in sr().list()] == ["action:a.safe"])
rf.write_text(good, encoding="utf-8")
check("seal: an older sealed copy (a backup) is a change", sr().changed)
again2 = sr(); again2.add(RULE, "ui"); clock[0] += 10
ring.down = True
try: again2.add({"key": "job:j2", "title": "t", "target": "t"}, "ui"); kept = True
except OSError: kept = False
try: again2.remove("action:a.safe"); gone = True
except OSError: gone = False
check("seal: the store vanishing mid-run refuses both a new permission and a revoke, memory matches the disk", not kept and not gone and [r["key"] for r in again2.list()] == ["action:a.safe"])
check("seal: with the store down from the start rules are read as before", [r["key"] for r in sr().list()] == ["action:a.safe"] and not sr().changed)
ring.down = False
check("seal: and the file is accepted when the store is back", not sr().changed and sr().has("action:a.safe"))
tm = sr(); tm.add({"key": "job:j3", "title": "t", "target": "t"}, "ui", minutes=5); clock[0] += 400
check("seal: a timed permission running out reseals the shorter list", not tm.has("job:j3") and not sr().changed and [r["key"] for r in sr().list()] == ["action:a.safe"])
r3 = Ring(); nd = pathlib.Path(tempfile.mkdtemp()); nf = nd / "r.json"
def nr(): return g.Rules(nf, now=lambda: clock[0], seal=sl.Seal(None, lambda: r3, "T", home="h3"))
check("seal: a new install has nothing to complain about and creates no file", not nr().changed and nr().notes == [] and not nf.exists())
# рецензія: файл, якого ніколи не було, не можна підкласти «як зі старої версії»
PLANT = [{"key": "ha:call:lock.unlock:lock.front", "title": "x", "target": "y", "by": "ui", "created": 1}]
nf.write_text(json.dumps(PLANT), encoding="utf-8")
check("seal: a permissions file planted where none existed is not in force", nr().changed and nr().list() == [] and not any(k for _, k, _ in nr().notes))
seen = nr(); seen.accept()
check("seal: the owner can dismiss the mark and the planted permission stays out", not seen.changed and not nr().changed and nr().list() == [])
# рецензія: підмінений файл, який не дає себе переписати, не має отримати печатку від самого ядра
own = nr(); own.add(RULE, "ui"); own.add({"key": "job:t", "title": "t", "target": "t"}, "ui", minutes=5)
nf.write_text(json.dumps(PLANT), encoding="utf-8")
real_replace = pathlib.Path.replace
def stuck(self, target):
    if pathlib.Path(target) == nf: raise PermissionError("read-only")
    return real_replace(self, target)
pathlib.Path.replace = stuck
try: own.add({"key": "job:n", "title": "n", "target": "n"}, "ui"); wrote = True
except OSError: wrote = False
clock[0] += 400; swept = own.has("job:t")                 # і вичерпання строку — теж запис, що не вдасться
pathlib.Path.replace = real_replace
after = nr()
check("seal: a failed write never seals what lies on disk", not wrote and not swept and after.changed and not after.has("ha:call:lock.unlock:lock.front"))
# рецензія: строковий дозвіл робили сталим, запис не вдався — у пам'яті він лишається строковим
after.accept(); after.add({"key": "job:p", "title": "p", "target": "p"}, "ui", minutes=5)
r3.down = True
try: after.add({"key": "job:p", "title": "p", "target": "p"}, "ui"); promoted = True
except OSError: promoted = False
r3.down = False
check("seal: a promotion that was not saved leaves the permission timed in memory too", not promoted and after.temporary("job:p") and "until" in after.list()[0])
# рецензія (другий прохід): файл із версії без печатки з непридатним рядком, і перший запис не вдався — дозволи лишаються
r4 = Ring(); od = pathlib.Path(tempfile.mkdtemp()); of = od / "r.json"
of.write_text(json.dumps([dict(RULE, by="ui", created=1), {"key": "job:bad", "title": "b", "target": "b", "until": "завтра"}]), encoding="utf-8")
def orr(): return g.Rules(of, now=lambda: clock[0], seal=sl.Seal(None, lambda: r4, "T", home="h4"))
pathlib.Path.replace = lambda self, target: (_ for _ in ()).throw(PermissionError("busy")) if pathlib.Path(target) == of else real_replace(self, target)
o1 = orr(); had = o1.has(RULE["key"])
pathlib.Path.replace = real_replace
check("seal: adopting an older file whose tidy-up write failed still leaves it accepted next time", had and not orr().changed and orr().has(RULE["key"]) and not orr().has("job:bad"))
gw8 = g.AgentGateway(types.SimpleNamespace(journal=Journal()), logging.getLogger("t"), g.Approvals(nd / "ap.json"), nr())
nf.write_text(json.dumps(PLANT), encoding="utf-8"); gw8.rules = nr(); gw8.accept_rules("ui")
check("seal: accepting through the gateway is journalled", gw8.describe()["rules_changed"] is False and any("переглянуто" in str(r) for r in gw8.facade.journal.rows))

# AH-298: невдача без картки (безпечна дія, сталий дозвіл) лишає слід у журналі
from aihome_cc import actions as _act, state as _st
class F298: pass
f298 = F298(); f298.__dict__.update({k: getattr(f, k) for k in dir(f) if not k.startswith("__")}); f298.journal = _act.Journal(pathlib.Path(tempfile.mkdtemp()) / "j.jsonl")
gw298 = g.AgentGateway(f298, logging.getLogger("t"), approvals=g.Approvals(pathlib.Path(tempfile.mkdtemp()) / "a.json"), rules=g.Rules(pathlib.Path(tempfile.mkdtemp()) / "r.json"))
def tries(tool, args):
    try: gw298.call(tool, args, "mcp:X")
    except g.GatewayError: return f298.journal.tail(1)[0]
r = tries("action_run", {"id": "bad"})
check("a safe action that failed is in the journal", (r["actor"], r["action"], r["ok"]) == ("mcp:X", "failed.action_run", False) and r["params"]["error"] == "не вийшло")
gw298.rules.add({"key": "job_run:j.conf", "title": "Запустити завдання", "target": "Бекап"}, "ui")
f298.jobs = type("J2", (Jobs,), {"run_now": lambda self, jid: (_ for _ in ()).throw(RuntimeError("зайнято"))})()
r = tries("job_run", {"id": "j.conf"})
check("…and one run under a standing permission, naming the permission", r["actor"] == "mcp:X (сталий дозвіл)" and r["action"] == "failed.job_run" and r["params"]["error"] == "зайнято")
def own(self, jid): f298.journal.add("mcp:X", "jobs.run", False, "сам записав"); raise RuntimeError("зайнято")
f298.jobs = type("J3", (Jobs,), {"run_now": own})(); n298 = len(f298.journal.tail(99)); tries("job_run", {"id": "j.conf"})
check("a failure the action has already logged is not logged twice", len(f298.journal.tail(99)) == n298 + 1)
n298 = len(f298.journal.tail(99))
for _ in range(3): tries("action_run", {"id": "bad"})
check("the same failure over and over is one row", len(f298.journal.tail(99)) == n298 + 1)
n298 = len(f298.journal.tail(99)); f298.jobs = Jobs(); gw298.call("job_run", {"id": "j.conf"}, "mcp:X"); tries("action_run", {"id": "bad"})
check("…but after something worked in between it is news again", [x["action"] for x in f298.journal.tail(99)[:2]] == ["failed.action_run", "jobs.run"])
for c298 in ("c1", "c2"):
    tk = _act.ORIGIN.set({"chat": c298}); tries("action_run", {"id": "bad"}); _act.ORIGIN.reset(tk)
check("…and so is the same failure in another conversation", [x["params"].get("chat") for x in f298.journal.tail(2)] == ["c2", "c1"])
# AH-232: що сталося б
g.foresee._BY_TOOL = {**g.foresee._BY_TOOL, "job_run": lambda f, a: ["Востаннє запускалось учора."]}
f298.actions = type("A2", (Actions,), {"preview": lambda self, aid, p: ["Plex зараз хтось дивиться."]})()
gw232 = g.AgentGateway(f298, logging.getLogger("t"), approvals=g.Approvals(pathlib.Path(tempfile.mkdtemp()) / "a.json"), rules=g.Rules(pathlib.Path(tempfile.mkdtemp()) / "r.json"))
n298, n_ran = len(f298.journal.tail(99)), len(ran)
dry = lambda t, a=None, **k: gw232.call("dry_run", {"tool": t, "args": a}, "mcp:X", **k)["result"]      # noqa: E731
r = dry("action_run", {"id": "plex.restart"})
check("dry run: says the owner would be asked, and what would happen", (r["would"], r["target"], r["effects"]) == ("ask", "Plex", ["Plex зараз хтось дивиться."]))
check("dry run: the mozok_ prefix is understood; safe runs at once, dangerous is refused", dry("mozok_action_run", {"id": "safe.one"})["would"] == "run" and dry("action_run", {"id": "boom"})["would"] == "refuse")
check("dry run: nothing ran, was asked for or journalled", len(ran) == n_ran and not gw232.approvals.pending() and len(f298.journal.tail(99)) == n298)
def dry_no(*a, **k):
    try: dry(*a, **k); return False
    except g.GatewayError: return True
check("dry run: wrong names and parameters are refused like in a real call", dry_no("nope") and dry_no("state") and dry_no("dry_run", {"tool": "state"}) and dry_no("action_run", {"id": "x"}) and dry_no("action_run", {"id": "safe.one", "z": 1}) and dry_no("action_run", "x"))
gw232.rules.add({"key": "job_run:j.conf", "title": "t", "target": "Бекап"}, "ui")
check("dry run: a standing permission counts, in an errand only if marked for errands", dry("job_run", {"id": "j.conf"})["would"] == "run" and dry("job_run", {"id": "j.conf"}, errand=True)["would"] == "ask")
gw232.call("action_run", {"id": "plex.restart"}, "mcp:X"); p232 = gw232.approvals.pending()[0]
check("the request carries the consequences", p232["effects"] == [{"note": "Plex зараз хтось дивиться."}] and "effects" not in _st.slim_approvals([p232], "view")[0])
# AH-308: розмова, що просила, — у самому записі
def ask308(chat, args):
    mark = _act.ORIGIN.set({"chat": chat} if chat else None)
    try: return gw232.call("action_run", args, "mcp:308")["approval_id"]
    finally: _act.ORIGIN.reset(mark)
from aihome_cc.approval_origin import named, origin_of      # noqa: E402
one = ask308("c1", {"id": "plex.restart"}); again = g.Approvals(gw232.approvals.path)
check("the conversation is in the record and outlives a restart; the same request from another one stays one, with the first name", ask308("c2", {"id": "plex.restart"}) == one and origin_of(again, one) == {"approval": one, "chat": "c1"})
chats308 = types.SimpleNamespace(chats=types.SimpleNamespace(chats={"c1": types.SimpleNamespace(meta={"title": "Сад"})})); rows = named(chats308, gw232.approvals.pending())
jp = tmp / "join.json"; ja = g.Approvals(jp); ja.request("mcp:c", "job_run", {"id": "j"}, "T", "x", "s", "confirm")
_act.ORIGIN.set({"chat": "c77"}); ja.request("mcp:c", "job_run", {"id": "j"}, "T", "x", "s", "confirm"); _act.ORIGIN.set(None)
check("a conversation that joins an earlier request is on the disk too", [q.get("chat") for q in json.loads(jp.read_text(encoding="utf-8"))] == ["c77"])
check("the card names the conversation; a client without one and a deleted one have no name", [r.get("chat_title") for r in rows if r["id"] == one] == ["Сад"] and "chat_title" not in named(chats308, [p232])[0] and "chat_title" not in named(chats308, [dict(p232, chat="gone")])[0])
check("a device without the full level sees neither the conversation nor its name", all(not {"chat", "chat_title"} & set(_st.slim_approvals(rows, lv)[-1]) for lv in ("view", "act")) and "chat_title" in _st.slim_approvals(rows, "full")[-1])
check("no conversation, an old record and an unknown id: no reference", origin_of(gw232.approvals, p232["id"])["chat"] is None and origin_of(gw232.approvals, "nope") == {"approval": "nope", "chat": None})
gw232.approvals.decide(one, False, "ui")
def meanwhile(*a):
    order.append([x["kind"] if "kind" in x else x.get("action") for x in f298.journal.tail(1)]); gw232.approvals.decide(gw232.approvals.pending()[-1]["id"], False, "ui"); return ["запізно"]
order = []; f298.actions.preview = meanwhile; r = gw232.call("action_run", {"id": "plex.restart"}, "mcp:Late")
check("the request is journalled before the consequences are worked out", "mcp.request" in str(order))
check("a request decided meanwhile is not touched by them", "effects" not in gw232.approvals.get(r["approval_id"]) and gw232.approvals.get(r["approval_id"])["state"] != "pending")
f298.actions.preview = lambda *a: 1 / 0
check("a preview that fails does not stop the request", gw232.call("action_run", {"id": "plex.restart"}, "mcp:Y")["status"] == "approval_required" and gw232.approvals.pending()[1]["effects"] == [])
f298.actions = Actions()
gw298._last_fail = None; add298 = f298.journal.add
def busy(*a, **k): raise OSError("журнал зайнятий")
f298.journal.add = busy
try: gw298._perform("action_run", {"id": "bad", "params": {}}, "mcp:X", "Т", "Ц"); seen298 = ""
except Exception as e: seen298 = str(e)
f298.journal.add = add298
check("a busy journal does not hide why the action failed", seen298 == "не вийшло")
class NoBegin(g.Approvals):
    def begin(self, rid): raise g.GatewayError(aq.BEGIN_FAILED)
gw299 = g.AgentGateway(f298, logging.getLogger("t"), approvals=NoBegin(pathlib.Path(tempfile.mkdtemp()) / "a.json"), rules=g.Rules(pathlib.Path(tempfile.mkdtemp()) / "r.json"))
f298.jobs = Jobs(); gw299.call("job_run", {"id": "j.conf"}, "mcp:X"); rid = gw299.approvals.pending()[0]["id"]; n298 = len(f298.journal.tail(99))
out = gw299.decide(rid, True, "ui"); new = f298.journal.tail(99)[:len(f298.journal.tail(99)) - n298]
check("an approved action that could not even start leaves one failure row", out["ok"] is False and [x["action"] for x in new] == ["failed.job_run", "mcp.approve"])

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
