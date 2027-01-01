"""Сервери MCP для Codex (AH-346): перелік, зміни, вхід і спільні маршрути. Codex замінено заступником, що тримає config.toml у пам'яті."""
import asyncio, copy, json, logging, re, threading, types
import _env  # noqa: F401 — ізольована тека даних
from _codex_server import Server
from aihome_cc import codex_mcp as c, codex_rpc, i18n, mcp_servers as m
from aihome_cc.adapters import http_mcp

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)
def said(fn):
    try: fn()
    except m.McpError as e: return str(e)
    return ""

USER = {"tool": {"command": "node", "args": ["srv.js", "--token", "ARGSECRET"], "env": {"API_KEY": "ENVSECRET", "MODE": "x"}, "tool_timeout_sec": 33},
        "web": {"url": "https://api.example.com/mcp?key=URLSECRET", "http_headers": {"Authorization": "HDRSECRET"}, "bearer_token_env_var": "T"},
        "asks": {"url": "https://login.example.com/mcp"}, "off": {"command": "x", "enabled": False}, "odd name": {"command": "y"}}
STATUS = {"data": [{"name": "tool", "authStatus": "unsupported", "runtimeStatus": "ready"}, {"name": "web", "authStatus": "bearerToken", "toolsError": "boom ENVSECRET"},
                   {"name": "asks", "authStatus": "notLoggedIn", "toolsError": "401"}, {"name": "here", "authStatus": "unsupported"},
                   {"name": "plug", "authStatus": "oAuth", "httpOrigin": "https://plug.example.com", "pluginId": "p1"}]}


class Codex(Server):
    user, project, writes, refuse, kinds = {}, {}, [], None, []

    def write(self, s):
        q = json.loads(s); me, i, p = q["method"], q.get("id"), q.get("params") or {}
        Codex.kinds.append((me, tuple(self.argv)))
        if me == "config/read":
            return self.put({"id": i, "result": {"config": {"mcp_servers": {**Codex.user, **(Codex.project if p.get("cwd") else {})}}}})
        if me == "mcpServerStatus/list": return self.put({"id": i, "result": STATUS})
        if me == "config/batchWrite":
            if Codex.refuse == "die": return self.kill()
            if Codex.refuse: return self.put({"id": i, "error": {"code": -32600, "message": Codex.refuse}})
            Codex.writes.append(p)
            for e in p["edits"]:
                *way, last = e["keyPath"].split("."); at = Codex.user
                for k in way[1:]: at = at[k]
                if e["value"] is None: at.pop(last, None)
                else: at[last] = e["value"]
            return self.put({"id": i, "result": {"status": "ok"}})
        super().write(s)


log = logging.getLogger("t"); log.addHandler(logging.NullHandler())
procs = []
def spawn(argv): procs.append(Codex(argv)); return procs[-1]
cli = types.SimpleNamespace(exe=lambda: "codex", _spawn=spawn)
ran = []
def runner(args, stdin, timeout):
    ran.append(args)
    return (1, "", "No authorization support detected for MCP server 'web' key=URLSECRET") if args[1] == "web" else (0, "Open https://login.example.com/?code=ONCE\nSuccessfully logged in", "")
Codex.user, Codex.project = copy.deepcopy(USER), {"here": {"command": "proj"}}
reg = c.CodexMcp(log, cli, cwd="C:/work", runner=runner)

L = reg.list(); S = {s["name"]: s for s in L["servers"]}; blob = json.dumps(L, ensure_ascii=False)
check("every server is listed", set(S) == {"tool", "web", "asks", "off", "odd name", "here", "plug"})
check("states", [S[n]["state"] for n in ("tool", "web", "asks", "off", "odd name", "plug")] == ["ok", "fail", "auth", "off", "unknown", "ok"])
check("scopes", [S[n]["scope"] for n in ("tool", "here", "plug")] == ["user", "project", "plugin"])
check("only the user's own servers can be changed", S["tool"]["editable"] and S["tool"]["removable"] and not any(S[n][k] for n in ("here", "plug", "odd name") for k in ("editable", "removable")))
check("no secret value leaves the core", not any(x in blob for x in ("URLSECRET", "HDRSECRET", "ARGSECRET", "ENVSECRET")))
check("names of variables and headers are shown", S["tool"]["env"] == ["API_KEY", "MODE"] and S["web"]["headers"] == ["Authorization"])
check("hidden values are marked", S["tool"]["args_hidden"] and S["web"]["url_hidden"])
check("Codex knows no SSE and no project scope", L["transports"] == ["stdio", "http"] and L["scopes"] == ["user"])
n = len(procs); reg.list(); check("the list is cached", len(procs) == n)
check("every session is closed", all(p.code is not None for p in procs))

reg.add({"name": "gh", "transport": "http", "url": "https://x.example.com/mcp", "headers": {"X-Key": "NEWSECRET"}})
check("adding uses Codex's own names of fields", Codex.user["gh"] == {"url": "https://x.example.com/mcp", "http_headers": {"X-Key": "NEWSECRET"}})
check("a secret never gets into a command line", not any("NEWSECRET" in " ".join(a) for _m, a in Codex.kinds))
check("SSE is refused in words", "SSE" in said(lambda: reg.add({"name": "s", "transport": "sse", "url": "http://x.example.com/"})))
check("project scope is refused", "одного проєкту" in said(lambda: reg.add({"name": "s", "command": "x", "scope": "local"})))
check("duplicate", "уже є" in said(lambda: reg.add({"name": "gh", "command": "x"})))
Codex.user["late"] = {"command": "z"}
check("a server added outside Mozok is seen before a change", "уже є" in said(lambda: reg.add({"name": "late", "command": "x"})))
check("a name cannot become a path in the config", "Назва" in said(lambda: reg.add({"name": "a.b", "command": "x"})))

reg.update("tool", {"transport": "stdio", "command": "node", "env": {"API_KEY": "", "NEW": "1"}})
check("only the changed field is written", [e["keyPath"] for e in Codex.writes[-1]["edits"]] == ["mcp_servers.tool.env"])
check("empty value keeps the old one, foreign fields stay", Codex.user["tool"] == {**USER["tool"], "env": {"API_KEY": "ENVSECRET", "NEW": "1"}})
reg.update("web", {"transport": "http", "headers": {}})
check("a removed field is removed", "http_headers" not in Codex.user["web"] and Codex.user["web"]["bearer_token_env_var"] == "T" and "URLSECRET" in Codex.user["web"]["url"])
n = len(Codex.writes); check("no change, no write", not reg.update("web", {"transport": "http", "headers": {}})["changed"] and len(Codex.writes) == n)
reg.update("late", {"transport": "http", "url": "https://late.example.com/"})
check("another type replaces the whole entry", Codex.user["late"] == {"url": "https://late.example.com/"})
for who in ("here", "plug", "odd name"):
    check(f"«{who}» is not changed", "змінити не можна" in said(lambda: reg.update(who, {"command": "x"})))
check("a project server is removed in its file", ".codex/config.toml" in said(lambda: reg.remove("here")))
check("an unknown server", "немає" in said(lambda: reg.remove("nope")))
reg.remove("late"); check("removed", "late" not in Codex.user)

before = copy.deepcopy(Codex.user)
Codex.refuse = "Invalid configuration: invalid value ENVSECRET in `mcp_servers.tool`"
e = said(lambda: reg.update("tool", {"transport": "stdio", "command": "other", "env": {}}))
check("Codex's words with a value are not repeated", "ENVSECRET" not in e and "не прийняв" in e and Codex.user == before)
Codex.refuse = "die"; check("a dead process is said plainly", "завершив роботу" in said(lambda: reg.add({"name": "q", "command": "x"}))); Codex.refuse = None

def login(name):
    reg.login(name)
    next((t.join(5) for t in threading.enumerate() if t.name == f"mcp-login-{name}"), None)
    return reg._logins[name]
check("login", login("asks")["ok"] and ran[-1] == ["login", "asks"])
check("the link of the login page is not kept", "ONCE" not in json.dumps(reg.list()))
bad = login("web"); check("no login support is said plainly", bad["ok"] is False and "не підтримує" in bad["text"] and "URLSECRET" not in bad["text"])
n = len(ran); check("agents under another user do not log in here", "окремим користувачем" in said(lambda: c.CodexMcp(log, cli, runner=runner, own_login=False).logout("asks")) and len(ran) == n)
none = c.CodexMcp(log, types.SimpleNamespace(exe=lambda: None, _spawn=spawn))
check("no Codex: unavailable, not an error", none.list()["available"] is False)
deaf = lambda argv: Server(argv, deaf=("config/read",))
try:
    with codex_rpc.Session(deaf, "codex", 0.3) as s: s.call("config/read", {}); late = ""
except codex_rpc.RpcError as x: late = str(x)
check("silence ends", "немає відповіді" in late)

# ---- слова помилок мають переклад ----
uk = [f"{w[:1].upper()}{w[1:]}." for _k, w in c._KNOWN] + ["Codex відмовив.", "Codex не підтримує серверів SSE.", "Codex не має серверів для одного проєкту: вони спільні для всіх.", "Сервер не підтримує входу через браузер.",
      "Codex не завершив вхід: Codex відмовив.", "Для Claude Code сервер додано, а для Codex — ні: Сервер «x» уже є.", said(lambda: reg.add({"name": "gh", "command": "x"})), said(lambda: reg.add({"name": "n", "command": "x", "env": {"A": ""}})), said(lambda: reg.add({"name": "n", "transport": "http", "url": "https://x/", "headers": {"a b": "1"}})),
      said(lambda: reg.add({"name": "n"})), said(lambda: reg.add({"name": "n", "transport": "http"})), "Claude Code: " + said(lambda: reg.add({"name": "a.b"})), said(lambda: reg.update("plug", {})), said(lambda: reg.remove("plugin:x")), said(lambda: reg.remove("here")), said(lambda: reg.remove("nope")), said(lambda: c.CodexMcp(log, cli, own_login=False).logout("x"))]
check("every message has an English text", [w for w in uk if re.search("[а-яіїєґ]", i18n.tr(w, "en"), re.I)] == [])

# ---- спільні маршрути ----
notes, claude = [], {"fail": ""}
class Claude(m.McpRegistry):
    def __init__(self): super().__init__(log, exe="x", runner=lambda *a: (0, "", "")); self.defs, self.asked = {}, 0
    def _definitions(self): return {n: ("user", d) for n, d in self.defs.items()}
    def _rows(self):
        self.asked += 1
        if claude["fail"]: raise m.McpError(claude["fail"])
        return [{"name": n, "state": "ok", "status": "", "transport": "stdio", "target": ""} for n in self.defs]
    def _add(self, name, scope, d): self.defs[name] = d
facade = types.SimpleNamespace(mcp=Claude(), mcp_codex=reg, journal=types.SimpleNamespace(add=lambda *a: notes.append(a)))
routes = {(r.path, next(iter(r.methods - {"HEAD"}))): r.endpoint for r in http_mcp.routes(facade, types.SimpleNamespace(v1=lambda fn, *_: fn))}
def api(method, name=None, body=None, **query):
    async def js(): return body
    rq = types.SimpleNamespace(json=js, query_params=query, path_params={"name": name} if name else {}, state=types.SimpleNamespace(actor="вікно"))
    r = asyncio.run(routes["/api/v1/mcp" + ("/{name:path}" if name else ""), method](rq)); return r.status_code, json.loads(r.body)
code, got = api("GET")
check("both lists in one answer", code == 200 and got["servers"] == [] and any(s["name"] == "gh" for s in got["codex"]["servers"]))
code, got = api("POST", body={"agent": "both", "name": "two", "command": "x", "scope": "local"})
check("one form, both agents", code == 200 and "two" in facade.mcp.defs and Codex.user["two"] == {"command": "x", "args": []} and [n[3] for n in notes][-2:] == ["Додано сервер MCP «two»", "Додано сервер MCP «two» (Codex)"])
code, got = api("POST", body={"agent": "both", "name": "gh", "command": "x"})
check("half done is said", code == 400 and "додано, а для Codex — ні" in got["error"] and "gh" in facade.mcp.defs)
code, got = api("POST", "two", {"agent": "codex", "remove": True})
check("removed only from Codex", code == 200 and "two" not in Codex.user and "two" in facade.mcp.defs)
check("without `agent` it is Claude Code, as before", api("POST", body={"name": "old", "command": "x"})[0] == 200 and "old" not in Codex.user)
check("unknown agent", api("POST", "two", {"agent": "both", "remove": True})[0] == 400 and api("POST", body={"agent": "z"})[0] == 400)
claude["fail"] = "немає зв'язку"; code, got = api("GET", refresh="1")
check("trouble of one agent does not hide the other", code == 200 and got["error"] == "немає зв'язку" and got["codex"]["servers"] and not got["codex"]["error"])

print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
