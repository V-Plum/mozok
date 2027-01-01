"""Рівень пристрою «запитання» (AH-325): кожен маршрут мережевого порту йому закрито, крім названих тут; запитання — лише текст."""
import json, logging, pathlib, re, tempfile, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import state as state_mod, web_access as wa
from aihome_cc.adapters import http_api
from starlette.testclient import TestClient

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def denied(resp, code): return resp.status_code == 403 and resp.json().get("code") == code

tmp = pathlib.Path(tempfile.mkdtemp()); log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
w = wa.WebAccess(log, tmp / "s.json", tmp / "ss.json"); w.configure(True)
state_mod.build = lambda f: {"state": "ok", "problems": 0, "mute": {"active": False}, "groups": [], "inbox": [], "at": 1}
f = types.SimpleNamespace(web=w, agents_on=True, lifecycle=types.SimpleNamespace(closing=None), journal=types.SimpleNamespace(add=lambda *a, **k: None),
                          config=types.SimpleNamespace(get=lambda k, d=None: d))
app = http_api.build_app(f, "SHELLTOKEN" * 4, lan=True)
c = TestClient(app, base_url="http://192.168.1.2:8790", client=("192.168.1.50", 5555))
c.post("/api/v1/web/pair", json={"code": w.new_code("ask")["code"], "name": "Планшет"}); sid = w.describe()["sessions"][0]["id"]
check("ask: paired", c.get("/api/v1/web/me").json()["level"] == "ask" and c.get("/api/v1/ha/info").json()["ask_level"] is True)
class Vo:
    asked = []
    def submit(self, device, actor, **kw): Vo.asked.append((device, actor, kw)); return type("T", (), {"public": lambda s: {"id": "t1", "state": "thinking"}})()
    def turn(self, tid, state, wait, guest=""): return {"id": tid, "state": "done", "guest": guest}
f.voice = Vo(); w.set_level(sid, "ask"); opened, closed_, sockets = set(), 0, set()
MINE = {("GET", "/api/v1/web/hello"), ("POST", "/api/v1/web/pair"), ("GET", "/mozok-ca.crt"), ("GET", "/api/v1/web/me"), ("POST", "/api/v1/web/logout"), ("POST", "/api/v1/web/owner"), ("GET", "/api/v1/ha/info"),
        ("POST", "/api/v1/voice/turn"), ("GET", "/api/v1/voice/turn/{turn_id}")}
OWN_KEY = {("GET", "/mcp"), ("POST", "/mcp"), ("DELETE", "/mcp"), ("POST", "/api/v1/chats/{chat_id}/permission")}      # інший ключ, сеанс пристрою там нічого не дає
def every(app):
    for r in app.routes:
        if hasattr(r, "methods") and getattr(r, "path", "") != "/":
            for m in (r.methods or {"GET"}) - {"HEAD"}: yield m, r.path
        elif type(r).__name__ == "WebSocketRoute": yield "WS", r.path
for m, path in every(c.app):
    url = re.sub(r"\{[^}]+\}", "x1", path)
    if m == "WS":
        try:
            with c.websocket_connect("ws://192.168.1.2:8790" + url) as ws: ws.receive_text()
            sockets.add(path)
        except Exception as e: closed_ += getattr(e, "code", None) == 4403; sockets |= set() if getattr(e, "code", None) == 4403 else {path}
    elif (m, path) not in MINE | OWN_KEY:
        r = c.request(m, url, **({} if m == "GET" else {"json": {}})); shut = denied(r, "ask_only") or denied(r, "local_only"); closed_ += shut
        if not shut: opened.add((m, path))
check(f"ask: every other route of the port is closed ({closed_})", not opened and closed_ > 60 or print("  ", opened))
check("ask: of the live channels only the short one for Home Assistant", sockets <= {"/api/v1/ha/events"} or print("  ", sockets))
r = c.post("/api/v1/voice/turn", json={"text": "що вдома", "device": "Кухня", "say": "зайве", "speak": True})
check("ask: a question goes as text, marked with its device, never spoken by a paid service", r.status_code == 200 and Vo.asked[-1] == ("Кухня", "web:Планшет", {"text": "що вдома", "speak": False, "guest": sid}))
c.post("/api/v1/voice/turn", content=b"RIFF", headers={"content-type": "audio/wav"}); check("ask: a recording is not taken", "audio" not in Vo.asked[-1][2])
check("ask: it reads only its own turns; the sound is not for it", c.get("/api/v1/voice/turn/t1").json()["guest"] == sid and denied(c.get("/api/v1/voice/turn/t1/audio"), "ask_only"))
w.set_level(sid, "full"); check("full: a question goes the usual way", c.post("/api/v1/voice/turn", json={"text": "х"}).status_code == 200 and not Vo.asked[-1][2].get("guest") and c.get("/api/v1/voice/turn/t1").json()["guest"] == "")
was_default = w.describe()["default_level"]; w.new_code("ask"); check("ask: a code of this level is not suggested for the next device", w.describe()["code"]["level"] == "ask" and w.describe()["default_level"] == was_default); w._code = None
w.set_level(sid, "ask"); row = next(x for x in w.describe()["sessions"] if x["id"] == sid)
check("ask: may not act, has no agents; an older core reads it as view only", not row["can_act"] and not row["agents"] and next(x for x in json.loads(w._ssp.read_text(encoding="utf-8")) if x["id"] == sid)["can_act"] is False)

from aihome_cc import voice_ask as va
from aihome_cc.agents import AgentError
class Down:
    def voice_folder(self): raise ConnectionError("Служба агентів не відповідає.")
try: va.conversation(types.SimpleNamespace(chats=types.SimpleNamespace(place=Down(), chats={})), "s", "Кухня", tmp / "no"); said = ""
except AgentError as e: said = str(e)
check("the agents' service is down: the device is told so", said == "Служба агентів не відповідає." and not (tmp / "no").exists())

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
