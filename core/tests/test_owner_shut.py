"""AH-317: ядро без ключа власника. У Linux зміни за токеном із файлу не приймаються; без перевірки — лише розробка."""
import os, types
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import owner as O

ok = fail = 0
def check(name, cond, detail=""):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name, detail)
v = O.Verifier("", "core", shut=True)
check("shut: nothing passes, whatever it carries", not any(f for s in (None, "", "1.a." + "0" * 64, O.sign("k", "core", v.boot, "POST", "/x")) for f in (v.plausible(s), v.check(s, "POST", "/x"))))
check("a key wins over shut", (lambda w: w.check(O.sign("k", "core", w.boot, "POST", "/x"), "POST", "/x") and not w.check(None, "POST", "/x"))(O.Verifier("k", "core", shut=True)))
check("development: no key, no check", O.Verifier("", "core").check(None, "POST", "/x"))
real, had = O.os, os.environ.pop("MOZOK_OWNER")
for system, env, key, want in (("posix", {}, "", True), ("posix", {"MOZOK_OWNER": "none"}, "", False), ("posix", {"MOZOK_OWNER": "x"}, "", True), ("posix", {}, "k", False), ("nt", {}, "", False)):
    O.os = types.SimpleNamespace(name=system, environ=env); check(f"{system} {env} {bool(key)}", O.closed(key) is want)
O.os = real
# ---- через справжні маршрути ----
from starlette.testclient import TestClient
from aihome_cc.adapters import http_api
done = []
f = types.SimpleNamespace(config={}, web=None, agents_on=True, _engine_objs={}, journal=types.SimpleNamespace(add=lambda *a, **k: None), lifecycle=types.SimpleNamespace(shutdown=done.append),
                          telegram=types.SimpleNamespace(describe=lambda: {"token": "canary"}))
kept, O.closed = O.closed, lambda key: True
app = TestClient(http_api.build_app(f, "T" * 40), base_url="http://127.0.0.1:8787", headers={"Authorization": "Bearer " + "T" * 40})
O.closed = kept
def says(r): return r.status_code, r.json().get("code")
posts = sorted({r.path for r in app.app.routes if "POST" in (getattr(r, "methods", None) or ()) and r.path.startswith("/api/v1/") and "{" not in r.path} - {"/api/v1/shutdown", "/api/v1/chat-ask"})
got = {p: says(app.post(p, json={})) for p in posts}
check("the token from the file changes nothing, on any route", len(posts) > 20 and all(v == (403, "owner_key") for v in got.values()), {p: v for p, v in got.items() if v != (403, "owner_key")})
check("nor reads what only the window reads", says(app.get("/api/v1/notifications/telegram")) == (403, "owner_key"))
check("the core cannot be switched off with it, only restarted", says(app.post("/api/v1/shutdown", json={"deliberate": True})) == (403, "owner_key") and done == [] and app.post("/api/v1/shutdown", json={}).status_code == 200 and done == [False], done)
check("the window learns that a signature is needed", app.get("/api/v1/boot").json()["signed"] is True)
from starlette.websockets import WebSocketDisconnect
try:
    with app.websocket_connect("/api/v1/agents/t1/io?token=" + "T" * 40): check("no terminal either", False)
except (WebSocketDisconnect, Exception) as e: check("no terminal either", getattr(e, "code", 0) in (4401, 4403), repr(e))
os.environ["MOZOK_OWNER"] = had
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
