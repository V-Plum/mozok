"""Читання стану дому на локальному порту (AH-255): лише з токеном, старий період без нього й журнал дій агентів (AH-238)."""
import sys, pathlib, tempfile
import _env  # noqa: F401 — ізольована тека даних
from _web_core import H, GW, fake, log, now
from aihome_cc.web_access import WebAccess
from aihome_cc.adapters import http_api
from starlette.testclient import TestClient

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
w = WebAccess(log, tmp / "s.json", tmp / "ss.json", clock=lambda: now[0]); w.configure(enabled=True); f = fake(w)
f.gateway = GW()
# ---- AH-255: стан дому й поведінка на локальному порту — лише з токеном ----
import logging as _lg, tempfile as _tf, time as _t, types as _t0
from aihome_cc import i18n as i18n_mod
from aihome_cc.agent_gateway import load_agent_token
f.status = lambda: {"s": 1}; f.telemetry = lambda: {"t": 1}
f.query_behavior = lambda *a: {"b": 1}; f.behavior_summary = lambda *a: {"bs": 1}
f.behavior_patterns = lambda **k: {"p": 1}; f.behavior_report = lambda **k: {"pr": 1}
V0 = ("/status", "/telemetry", "/behavior", "/behavior/summary", "/patterns", "/patterns/report")
AG = {"Authorization": "Bearer " + load_agent_token()}
shut = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4), base_url="http://127.0.0.1:8787")
# ---- AH-238: журнал сам знає розмову й запит, з яких прийшла дія агента ----
from aihome_cc.actions import Journal as _J, ORIGIN as _OR
from aihome_cc import agent_log as _al
keep_ = (f.gateway, f.journal, getattr(f, "chats", None))
f.journal = _J(pathlib.Path(_tf.mkdtemp()) / "journal.jsonl")
class GW3:
    recs = {"ap_1": {"id": "ap_1", "actor": "mcp:Claude Code", "tool": "ha_call", "title": "Увімкнути", "target": "Лампа", "summary": "світло", "state": "failed", "ok": False, "result": "500"}}
    approvals = _t0.SimpleNamespace(get=lambda rid: GW3.recs[rid], recent=lambda n=20: list(GW3.recs.values()))
    def call(self, tool, args, actor, errand=False):
        if tool == "job_run":
            f.journal.add(actor, "jobs.run", True, "Запущено завдання «Копія»"); return {"status": "ok", "result": "ok"}
        GW3.recs["ap_1"]["chat"] = (_OR.get() or {}).get("chat") or ""; f.journal.add(actor, "mcp.request", True, "Запит"); return {"status": "approval_required", "approval_id": "ap_1"}
    def decide(self, rid, approve, by, always=False, minutes=None):
        f.journal.add(by, "mcp.approve", True, "Дозволено"); f.journal.add("mcp:Claude Code (дозволив ui)", "failed.ha_call", False, "500", {"title": "Увімкнути", "target": "Лампа", "error": "500"}); return dict(self.recs[rid])
    def describe(self): return {"pending": [], "recent": [], "rules": []}
f.gateway = GW3()
f.chats = _t0.SimpleNamespace(chats={}, by_key=lambda cid, key: _t0.SimpleNamespace(is_errand=lambda: False, meta={}) if (cid, key) == ("c1", "k1") else None)
def tool_(name, **h): return shut.post("/api/agent/mcp", headers={**AG, **h}, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": {}}})
mine_ = {"x-mozok-chat": "c1", "x-mozok-chat-key": "k1"}
codes_ = [tool_("mozok_job_run", **mine_).status_code, tool_("mozok_ha_call", **mine_).status_code, tool_("mozok_job_run").status_code, tool_("mozok_job_run", **{"x-mozok-chat": "c1", "x-mozok-chat-key": "no"}).status_code]
rows_ = f.journal.tail(10)[::-1]
check("journal: the row knows its conversation, a call from outside has none, a wrong key is refused", codes_ == [200, 200, 200, 401] and [x["params"].get("chat") for x in rows_] == ["c1", "c1", None])
check("journal: an approved action that failed leaves a row with the conversation and the request", shut.post("/api/v1/approvals/ap_1", headers=H, json={"approve": True}).status_code == 200
      and (lambda x: (x["action"], x["ok"], x["params"]["chat"], x["params"]["approval"], x["params"]["error"]))(f.journal.tail(1)[0]) == ("failed.ha_call", False, "c1", "ap_1", "500"))
f.journal.add("mcp:Codex", "jobs.run", True, "підробка", {"chat": "victim", "approval": "ap_other", "x": 1})
check("journal: an agent cannot name a conversation or a request itself", f.journal.tail(1)[0]["params"] == {"x": 1})
f.journal.add("ui", "jobs.run", True, "власник")
check("journal: the owner's later rows carry nothing of it", f.journal.tail(1)[0]["params"] == {})
g_ = {g["kind"]: g for g in shut.get("/api/v1/agents/log", headers=H).json()["week"]}
check("the log shows it with the request", g_["devices"]["failed"] == 1 and g_["devices"]["items"][0]["request"]["summary"] == "світло" and g_["jobs"]["n"] == 3)
f.gateway, f.journal, f.chats = keep_
check("read routes: no token → 401 with a hint, on every one of them", all(shut.get(p).status_code == 401 and "agent_token" in shut.get(p).json()["hint"] for p in V0))
check("read routes: a wrong or empty token is refused too", all(shut.get("/status", headers={"Authorization": h}).status_code == 401 for h in ("Bearer x", "Bearer ", "Basic abc", ""))
      and shut.get("/status?token=nope").status_code == 401)
check("read routes: the agents' token opens them", all(shut.get(p, headers=AG).status_code == 200 for p in V0) and shut.get("/status", headers=AG).json() == {"s": 1})
check("read routes: the shell token opens them as well", shut.get("/telemetry", headers=H).json() == {"t": 1})
check("health stays open: it only says alive, that it is Mozok and which one", shut.get("/health").status_code == 200 and shut.get("/health").json() == {"status": "ok", "app": "mozok", "version": __import__("aihome_cc").__version__})
check("the agents' token still opens nothing of the window's API", shut.get("/api/v1/state", headers=AG).status_code == 401)
class _Log:
    def __init__(self): self.rows = []
    def warning(self, m, *a): self.rows.append(m % a)
    info = warning
lg = _Log()
soft = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, open_read=_t.time() + 3600, log=lg), base_url="http://127.0.0.1:8787")
check("grace period: a request without a token still passes", soft.get("/status").json() == {"s": 1} and soft.get("/status").status_code == 200)
check("grace period: it is logged once per route, not on every request, and never for a request with a token",
      len(lg.rows) == 1 and "/status" in lg.rows[0] and soft.get("/telemetry").status_code == 200 and len(lg.rows) == 2
      and soft.get("/behavior", headers=AG).status_code == 200 and len(lg.rows) == 2)
over = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, open_read=_t.time() - 1, log=lg), base_url="http://127.0.0.1:8787")
check("grace period over: closed", over.get("/status").status_code == 401 and len(lg.rows) == 2)
check("read routes: HEAD and the agents' token in the address are refused as well", shut.head("/status").status_code == 401
      and shut.get("/status?token=" + AG["Authorization"][7:]).status_code == 401)
class _Jr:
    def __init__(self): self.rows = []
    def add(self, *a): self.rows.append(a)
keep_j = getattr(f, "journal", None); f.journal = _Jr(); lg2 = _Log()
soft2 = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, open_read=_t.time() + 6 * 86400, log=lg2), base_url="http://127.0.0.1:8787")
real_time = _t.time; soft2.get("/status"); soft2.get("/status")
check("grace period: the owner sees it in the journal, once", len(f.journal.rows) == 1 and f.journal.rows[0][1] == "api.open_read" and "/status" in f.journal.rows[0][3]
      and i18n_mod.tr(f.journal.rows[0][3], "en").startswith("Request /status came without a token"))
http_api.time.time = lambda: real_time() + 1800; soft2.get("/status"); half = len(lg2.rows)
http_api.time.time = lambda: real_time() + 90000
r_day = soft2.get("/status"); day = (len(lg2.rows), len(f.journal.rows))
http_api.time.time = lambda: real_time() + 7 * 86400
r_late = soft2.get("/status"); http_api.time.time = real_time
check("grace period: no second warning within a day, one more a day later, and a refusal once the period is over",
      half == 1 and r_day.status_code == 200 and day == (2, 2) and r_late.status_code == 401 and len(lg2.rows) == 2)
f.journal = keep_j
for bad in ("nan", "inf", "-inf", "1e999", "soon", ""):
    odd = TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, open_read=float(bad) if bad not in ("soon", "") else 0.0, log=lg), base_url="http://127.0.0.1:8787")
    check("an odd deadline (%s) never opens the routes" % bad, odd.get("/status").status_code == 401)
check("a deadline further than a week away is not believed either", TestClient(http_api.build_app(f, "SHELLTOKEN" * 4, open_read=_t.time() + 30 * 86400, log=lg),
                                                                             base_url="http://127.0.0.1:8787").get("/status").status_code == 401)
# файл періоду: порядок запуску як у справжньому ядрі — спершу період, потім токени
import subprocess as _sp, json as _js
probe = ("import sys, json, pathlib, tempfile, os\n"
         "d = tempfile.mkdtemp(); os.environ['MOZOK_DATA'] = d\n"
         "sys.path.insert(0, sys.argv[1])\n"
         "from aihome_cc import paths\n"
         "from aihome_cc.adapters import http_api\n"
         "import aihome_cc.core as core, inspect\n"
         "src = inspect.getsource(core.AppCore.__init__)\n"
         "first = http_api.open_read_until(); http_api.load_token()\n"
         "again = http_api.open_read_until()\n"
         "print(json.dumps({'order': src.index('open_read_until()') < src.index('load_token()'), 'first': first, 'again': again,\n"
         "                  'file': (paths.STATE / 'open_read_until').read_text()}))\n")
out = _sp.run([sys.executable, "-X", "utf8", "-c", probe, str(pathlib.Path(__file__).resolve().parents[1])], capture_output=True, text=True, timeout=60)
got = _js.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 and out.stdout.strip() else {}
check("a new install gets no grace period, in the real start order and after its tokens appear: %s" % (out.stderr[-300:] if not got else ""),
      got.get("order") is True and got.get("first") == 0.0 and got.get("again") == 0.0 and got.get("file") == "0")
NOW = 1_000_000.0; WEEK = http_api.OPEN_READ_DAYS * 86400
def gdir(*names):
    d = pathlib.Path(_tf.mkdtemp())
    for n in names: (d / n).write_text("x")
    return d / "open_read_until"
gf = gdir()
check("no tokens in the state folder → new install → closed, and it is written down", http_api.open_read_until(gf, now=lambda: NOW) == 0.0 and gf.read_text() == "0")
gf2 = gdir("api_token")
first = http_api.open_read_until(gf2, now=lambda: NOW)
check("an existing install gets a week from the first start of the new core", first == NOW + WEEK)
check("the agents' token alone also marks an existing install (the shell token may have been rotated)", http_api.open_read_until(gdir("agent_token"), now=lambda: NOW) == NOW + WEEK)
check("restarts do not extend it, and it ends", http_api.open_read_until(gf2, now=lambda: NOW + 86400) == first and http_api.open_read_until(gf2, now=lambda: NOW + WEEK + 5) == first < NOW + WEEK + 5)
gf2.write_text(str(NOW + WEEK + 900))
check("a date past the week is refused too", http_api.open_read_until(gf2, now=lambda: NOW) == 0.0)
gf2.write_text(str(NOW + WEEK + 120))
check("a couple of minutes of clock correction do not cancel the period", http_api.open_read_until(gf2, now=lambda: NOW) == NOW + WEEK + 120)
for bad in ("99999999999", "inf", "1e999", "nan", "soon", ""):
    gf2.write_text(bad)
    check("a damaged or hand-edited file (%r) means closed, on every start" % bad, http_api.open_read_until(gf2, now=lambda: NOW) == 0.0
          and http_api.open_read_until(gf2, now=lambda: NOW + 3 * WEEK) == 0.0)
from aihome_cc import agent_guard as _ag
check("agents are kept away from the deadline file like from the tokens", "open_read_until" in _ag.STATE_FILES)

# сервер MCP для агентів справді надсилає токен (без нього після переходу він лишився б без стану дому)
import importlib.util as _iu
if _iu.find_spec("mcp") is None:
    print("the mcp package is not installed: the MCP server check is skipped")
else:
    import http.server, os as _os, threading as _th, importlib
    seen = []; answer = [200]
    class _Hd(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            self.send_response(answer[0]); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b'{"ok": 1}')
        def log_message(self, *a): pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Hd); _th.Thread(target=srv.serve_forever, daemon=True).start()
    _os.environ["AIHOME_CORE_URL"] = "http://127.0.0.1:%d" % srv.server_address[1]
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    ms = importlib.import_module("mcp_server")
    try:
        check("the agents' MCP server reads the home state with the agents' token", ms._get("/status") == {"ok": 1} and seen == [("/status", AG["Authorization"])])
        answer[0] = 401
        e401 = ms._get("/status")["error"]
        check("a refused token is explained as such, not as a dead core", "не прийняло токен" in e401 and "недоступне" not in e401)
        real = ms._TOKEN_FILE; td = pathlib.Path(_tf.mkdtemp())
        ms._TOKEN_FILE = str(td / "none")
        check("a missing token file is named", "немає токена агентів" in ms._get("/status")["error"] and "MOZOK_DATA" in ms._get("/status")["error"])
        SECRET = "S3CRETtokenS3CRETtokenS3CRETtokenS3CRET"
        for name, raw in (("bom", b"\xef\xbb\xbf" + SECRET.encode()), ("newline", (SECRET[:20] + "\n" + SECRET[20:]).encode()), ("utf16", SECRET.encode("utf-16"))):
            (td / name).write_bytes(raw); ms._TOKEN_FILE = str(td / name)
            for res in (ms._get("/status"), ms._call("x", {})):
                txt = _js.dumps(res, ensure_ascii=False)
                check("a damaged token file (%s) never puts the token into the error text" % name, "пошкоджено" in txt and "S3CRET" not in txt and SECRET[:20] not in txt)
        ms._TOKEN_FILE = real
        srv.shutdown(); srv.server_close(); n_seen = len(seen)
        dead = ms._get("/status")["error"]
        check("a dead core is said plainly, without the token", "недоступне" in dead and AG["Authorization"][7:] not in dead and len(seen) == n_seen)
    finally:
        srv.shutdown(); srv.server_close()


print(f"{ok} ok, {fail} fail")
