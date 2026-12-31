"""Тести MCP по HTTP (AH-169): під'єднання з токенами, розбір JSON-RPC, сам маршрут на мережевому застосунку."""
import sys, json, logging, pathlib, tempfile, types, hashlib
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import mcp_http as m, agent_gateway as g

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

tmp = pathlib.Path(tempfile.mkdtemp())
clock = [1000.0]
links = m.Links(tmp / "links.json", now=lambda: clock[0])

# ---- під'єднання ----
rec, tok = links.create("  Claude Code\tна Office-PC ")
check("create", rec["name"] == "Claude Code на Office-PC" and tok.startswith("mzk_") and len(tok) > 40 and rec["used"] is None)
stored = (tmp / "links.json").read_text(encoding="utf-8")
check("token not stored, only its hash", tok not in stored and hashlib.sha256(tok.encode()).hexdigest() in stored)
check("public has no hash", "hash" not in rec and all("hash" not in r for r in links.list()))
def refused(fn, *a):
    try: fn(*a)
    except g.GatewayError: return True
    return False
check("empty and duplicate names refused", refused(links.create, " ") and refused(links.create, "claude code на office-pc"))
check("bad tokens", links.check("") is None and links.check("mzk_nope") is None and links.check(tok[:-1]) is None)
hit = links.check(tok, "192.168.1.7")
check("good token", hit["id"] == rec["id"] and hit["used"] == 1000.0 and hit["ip"] == "192.168.1.7")
check("survives restart", m.Links(tmp / "links.json").check(tok)["name"] == rec["name"])
rec2, tok2 = links.create("Другий")
check("tokens differ", tok2 != tok and links.check(tok2)["id"] == rec2["id"])
links.revoke(rec2["id"])
check("revoked token dead, other alive", links.check(tok2) is None and links.check(tok) is not None)
try:
    links.revoke("al_nope"); check("revoke unknown", False)
except KeyError:
    check("revoke unknown", True)
for i in range(m.MAX_LINKS - 1): links.create(f"n{i}")
check("limit", refused(links.create, "зайве"))

# ---- JSON-RPC ----
calls = []
class Gw:
    def __init__(self): self.status = ["pending", "pending", "done"]
    def call(self, tool, args, actor):
        calls.append((tool, args, actor))
        if tool == "boom": raise RuntimeError("x")
        if tool == "nope": raise g.GatewayError("Інструмента немає.")
        if tool == "approval_status": return {"status": "ok", "result": {"status": self.status.pop(0) if self.status else "done"}}
        if tool == "action_run": return {"status": "approval_required", "approval_id": "ap_1"}
        return {"status": "ok", "result": {"tool": tool}}
gw = Gw()
h = lambda msg: m.handle(gw, msg, "mcp:A", sleep=lambda s: None)
r = h({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "c"}}})
check("initialize echoes known version", r["result"]["protocolVersion"] == "2025-06-18" and r["result"]["serverInfo"]["name"] == "mozok" and "tools" in r["result"]["capabilities"])
check("unknown version → ours", h({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}})["result"]["protocolVersion"] == m.PROTOCOLS[0])
check("notification → no reply", h({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None)
check("ping", h({"jsonrpc": "2.0", "id": "p", "method": "ping"}) == {"jsonrpc": "2.0", "id": "p", "result": {}})
tools = h({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
by = {t["name"]: t for t in tools}
check("tools: whole catalogue + wait", len(tools) == len(g.TOOLS) + 1 and "mozok_approval_wait" in by and all(t["description"] and t["inputSchema"]["type"] == "object" for t in tools))
check("no approve/decide/link tools", not any(k in n for n in by for k in ("approve", "decide", "link", "rule", "setting")))
check("schema: required and optional", by["mozok_job_log"]["inputSchema"]["required"] == ["id"] and by["mozok_job_log"]["inputSchema"]["properties"]["lines"] == {"type": "integer"})
check("schema: union", by["mozok_notifications_mute"]["inputSchema"]["properties"]["minutes"] == {"anyOf": [{"type": "number"}, {"type": "null"}]})
check("read-only hint", by["mozok_state"]["annotations"]["readOnlyHint"] is True and by["mozok_action_run"]["annotations"]["readOnlyHint"] is False)
r = h({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "mozok_jobs_list", "arguments": {}}})
check("call ok", r["result"]["isError"] is False and r["result"]["structuredContent"] == {"status": "ok", "result": {"tool": "jobs_list"}}
      and json.loads(r["result"]["content"][0]["text"]) == r["result"]["structuredContent"] and calls[-1] == ("jobs_list", {}, "mcp:A"))
r = h({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "mozok_action_run", "arguments": {"id": "plex.restart"}}})
check("approval_required is not an error", r["result"]["isError"] is False and r["result"]["structuredContent"]["approval_id"] == "ap_1")
r = h({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "mozok_nope"}})
check("gateway refusal → isError with text", r["result"]["isError"] is True and "немає" in r["result"]["structuredContent"]["error"])
check("core crash → isError, session survives", h({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "mozok_boom"}})["result"]["isError"] is True)
check("foreign tool name refused", h({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "get_status"}})["result"]["isError"] is True)
n = len(calls)
r = h({"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "mozok_approval_wait", "arguments": {"id": "ap_1", "timeout_sec": 30}}})
check("wait polls until decided", r["result"]["structuredContent"]["result"]["status"] == "done" and len(calls) == n + 3 and calls[-1] == ("approval_status", {"id": "ap_1"}, "mcp:A"))
check("unknown method", h({"jsonrpc": "2.0", "id": 9, "method": "resources/list"})["error"]["code"] == -32601)
check("invalid request", h({"id": 1})["error"]["code"] == -32600 and h("x")["error"]["code"] == -32600)

# ---- маршрут на мережевому застосунку ----
from starlette.testclient import TestClient
from aihome_cc.adapters import http_api
from aihome_cc import web_access
web = types.SimpleNamespace(auth=lambda c, ip="", secure=None: None, plain_ok=True, describe=lambda: {"enabled": True, "urls": ["http://192.168.1.5:8788"], "host": "HOME-PC", "named_url": "http://home-pc:8788", "port": 8788})
jr = []
facade = types.SimpleNamespace(web=web, links=m.Links(tmp / "l2.json"), gateway=gw,
                               journal=types.SimpleNamespace(add=lambda *a, **k: jr.append(a)))
import socket
host = socket.gethostname().lower() + ":8788"
lan = TestClient(http_api.build_app(facade, "shelltoken-" + "x" * 32, lan=True), base_url="http://" + host, client=("192.168.1.7", 5000))
loc = TestClient(http_api.build_app(facade, "shelltoken-" + "x" * 32), base_url="http://127.0.0.1:8787", client=("127.0.0.1", 5000))
SH = {"Authorization": "Bearer shelltoken-" + "x" * 32}
r = loc.post("/api/v1/agent-links", json={"name": "Office-PC"}, headers=SH)
T = r.json()["token"]; lid = r.json()["created"]["id"]
check("owner creates a link (local)", r.status_code == 200 and r.json()["urls"] == ["http://192.168.1.5:8788/mcp", "http://home-pc:8788/mcp"] and len(r.json()["links"]) == 1)
check("list has no token", T not in loc.get("/api/v1/agent-links", headers=SH).text)
check("journal has no token", jr and all(T not in str(x) for x in jr))
check("create needs the shell token", loc.post("/api/v1/agent-links", json={"name": "x"}).status_code == 401
      and loc.post("/api/v1/agent-links", json={"name": "x"}, headers={"Authorization": "Bearer " + T}).status_code == 401)
check("bad name → 400", loc.post("/api/v1/agent-links", json={"name": ""}, headers=SH).status_code == 400)
check("links are not manageable from the LAN port", lan.post("/api/v1/agent-links", json={"name": "x"}, headers={"Authorization": "Bearer " + T}).status_code == 401)
check("no /mcp on the local port", loc.post("/mcp", json={}, headers={"Authorization": "Bearer " + T}).status_code == 404)
A = {"Authorization": "Bearer " + T}
init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
r = lan.post("/mcp", json=init)
check("no token → 401", r.status_code == 401 and r.headers.get("www-authenticate") == "Bearer")
check("wrong / shell token → 401", lan.post("/mcp", json=init, headers={"Authorization": "Bearer mzk_x"}).status_code == 401 and lan.post("/mcp", json=init, headers=SH).status_code == 401)
r = lan.post("/mcp", json=init, headers=A)
check("initialize over HTTP", r.status_code == 200 and r.headers["content-type"].startswith("application/json") and r.json()["result"]["serverInfo"]["name"] == "mozok")
check("notification → 202", lan.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=A).status_code == 202)
check("GET → 405", lan.get("/mcp", headers=A).status_code == 405)
check("broken JSON → 400", lan.post("/mcp", content=b"{", headers=A).status_code == 400)
r = lan.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "mozok_state", "arguments": {}}}, headers=A)
check("call: actor is the link name", r.json()["result"]["structuredContent"]["status"] == "ok" and calls[-1] == ("state", {}, "mcp:Office-PC"))
r = lan.post("/mcp", json=[init, {"jsonrpc": "2.0", "method": "notifications/initialized"}, {"jsonrpc": "2.0", "id": 2, "method": "ping"}], headers=A)
check("batch", r.status_code == 200 and [x["id"] for x in r.json()] == [1, 2])
check("foreign origin refused", lan.post("/mcp", json=init, headers=dict(A, Origin="http://evil.example")).status_code == 403)
out = TestClient(http_api.build_app(facade, "s" * 40, lan=True), base_url="http://" + host, client=("8.8.8.8", 5000))
check("public address refused", out.post("/mcp", json=init, headers=A).status_code == 403)
check("used recorded", facade.links.list()[0]["ip"] == "192.168.1.7")
check("revoke", loc.post("/api/v1/agent-links/" + lid, json={"revoke": True}, headers=SH).status_code == 200 and lan.post("/mcp", json=init, headers=A).status_code == 401)
check("revoke unknown → 404", loc.post("/api/v1/agent-links/al_x", json={"revoke": True}, headers=SH).status_code == 404)

print(f"{ok} ok, {fail} fail")
sys.exit(1 if fail else 0)
